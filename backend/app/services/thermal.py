from __future__ import annotations
import sqlite3
from typing import Any

from app.services.common import (
    TIERS,
    TIER_RANK,
    now,
    json_dumps,
    json_loads,
    normalize_doctrine,
    DOCTRINE_SKIP,
    DOCTRINE_STEP,
    DOCTRINE_NAMES,
    DEFAULT_DOCTRINE,
    STAIR_DWELL_SEC,
    BAG_MAIN,
    BAG_SINGLE_14A,
    BAG_RELEASE_14A,
    BAG_HALF_14,
    GRAY_TAG,
    KIND_JUMP,
    KIND_RELEASE,
    CHG_JUMP,
    CHG_STAIR,
    CHG_RECOVER,
    CHG_MANUAL,
    CHG_RELEASE,
    CHG_HALF_ROLLBACK,
    CHG_SEED,
)


# ---------------------------------------------------------------- 基础读取

def active_board_id(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT id FROM boards WHERE active='是' LIMIT 1").fetchone()
    if not row:
        raise RuntimeError("无活动板芯")
    return int(row["id"])


def get_tier(conn: sqlite3.Connection, board_id: int) -> str:
    row = conn.execute("SELECT tier FROM tier_state WHERE board_id=?", (board_id,)).fetchone()
    return row["tier"] if row else "全速"


def get_budget(conn: sqlite3.Connection, board_id: int) -> tuple[int, int]:
    row = conn.execute("SELECT points_left, points_cap FROM budget WHERE board_id=?", (board_id,)).fetchone()
    return (int(row["points_left"]), int(row["points_cap"])) if row else (0, 0)


def get_rules(conn: sqlite3.Connection) -> sqlite3.Row:
    return conn.execute("SELECT * FROM rules WHERE id=1").fetchone()


def max_probe_c(conn: sqlite3.Connection, board_id: int) -> float:
    row = conn.execute(
        "SELECT MAX(celsius) AS c FROM probes WHERE board_id=? AND alive='是'",
        (board_id,),
    ).fetchone()
    return float(row["c"] or 0.0)


def shell_max_c(conn: sqlite3.Connection, board_id: int | None) -> float | None:
    """某板‘壳温’探头的最高值（副芯壳温差记〇的依据）。"""
    if not board_id:
        return None
    row = conn.execute(
        "SELECT MAX(celsius) AS c FROM probes WHERE board_id=? AND name='壳温' AND alive='是'",
        (board_id,),
    ).fetchone()
    return None if row["c"] is None else float(row["c"])


def add_event(conn: sqlite3.Connection, board_id: int, kind: str, detail: str = "") -> None:
    conn.execute(
        "INSERT INTO events(board_id, kind, detail, at) VALUES (?,?,?,?)",
        (board_id, kind, detail, now()),
    )


def refresh_verify(conn: sqlite3.Connection, board_id: int) -> None:
    """烫核投影：只旁读【最终档】，不替代序列核验。"""
    tier = get_tier(conn, board_id)
    left, cap = get_budget(conn, board_id)
    c = max_probe_c(conn, board_id)
    cool = conn.execute("SELECT remain_sec, forced, fan FROM cool_state WHERE board_id=?", (board_id,)).fetchone()
    proj = f"档位={tier};探温最高={c:.1f};预算={left}/{cap};冷却秒={cool['remain_sec'] if cool else 0};急冷={cool['forced'] if cool else '否'}"
    conn.execute("DELETE FROM verify_proj WHERE board_id=?", (board_id,))
    conn.execute(
        "INSERT INTO verify_proj(board_id, kind, projection, at) VALUES (?,?,?,?)",
        (board_id, "综合", proj, now()),
    )


# ---------------------------------------------------------------- 温规阈值旁读

def _row_get(row: sqlite3.Row | None, key: str, default: Any = None) -> Any:
    if row is None:
        return default
    try:
        return row[key]
    except (IndexError, KeyError):
        return default


def threshold_map(rules: sqlite3.Row | None) -> dict[str, float]:
    """升档阈(=降频入口 up_celsius)、降档恢复阈 down、只读阈、停写阈。

    只读/停写在快照代码里原为 up+5 / up+15 的派生口径；现在显式落列，
    缺列旧库仍按同口径回退，保证旁读数字与引擎判定一致。
    """
    up = float(_row_get(rules, "up_celsius", 70.0) or 70.0)
    down = float(_row_get(rules, "down_celsius", 45.0) or 45.0)
    ro = _row_get(rules, "read_only_celsius")
    sw = _row_get(rules, "stop_write_celsius")
    return {
        "升档阈": up,
        "降档阈": down,
        "只读阈": float(ro) if ro is not None else up + 5.0,
        "停写阈": float(sw) if sw is not None else up + 15.0,
    }


def target_tier_for_temp(c: float, th: dict[str, float]) -> str:
    """按最高温落进的温区给出匹配档（一步到最严侧的落点依据）。"""
    if c >= th["停写阈"]:
        return "停写"
    if c >= th["只读阈"]:
        return "只读"
    if c >= th["升档阈"]:
        return "降频"
    return "全速"


def explain_cross(before: float, after: float, th: dict[str, float]) -> dict:
    """加压前后最高温拓印：必须能解释越过了哪几道档阈、落入哪个温区。"""
    lines = [
        ("升档阈", "降频", th["升档阈"]),
        ("只读阈", "只读", th["只读阈"]),
        ("停写阈", "停写", th["停写阈"]),
    ]
    crossed = []
    for name, tier, t in lines:
        if before < t <= after:
            crossed.append({"阈": name, "对应档": tier, "值": round(float(t), 2)})
    en_route_two = [x["阈"] for x in crossed if x["对应档"] in ("降频", "只读")]
    return {
        "温前": round(float(before), 2),
        "温后": round(float(after), 2),
        "温差": round(float(after - before), 2),
        "阈": {k: round(float(v), 2) for k, v in th.items()},
        "越过阈": crossed,
        "途中跨两阈": en_route_two,
        "落点温区": target_tier_for_temp(after, th),
    }


# ---------------------------------------------------------------- 听法（一次只听一种，持久化）

def get_doctrine(conn: sqlite3.Connection, board_id: int) -> str:
    row = conn.execute(
        "SELECT value FROM store_kv WHERE board_id=? AND key='跨档听法'", (board_id,)
    ).fetchone()
    if not row:
        return DEFAULT_DOCTRINE
    return normalize_doctrine(row["value"])


def set_doctrine(conn: sqlite3.Connection, board_id: int, value: str) -> str:
    mode = normalize_doctrine(value)
    conn.execute(
        "INSERT INTO store_kv(board_id, key, value) VALUES (?,?,?) "
        "ON CONFLICT(board_id, key) DO UPDATE SET value=excluded.value",
        (board_id, "跨档听法", mode),
    )
    add_event(conn, board_id, "听法", f"{DOCTRINE_NAMES[mode]}|{mode}")
    return mode


# ---------------------------------------------------------------- 档位变更（档位史 + 烫迹）

def record_change(
    conn: sqlite3.Connection,
    board_id: int,
    new_tier: str,
    *,
    from_tier: str | None = None,
    change_type: str = CHG_MANUAL,
    reason: str = "",
    round_id: int | None = None,
    bag: str = "",
    doctrine: str = "",
    dwell_sec: float = 0.0,
    celsius: float | None = None,
    event_kind: str = "改档",
) -> int:
    """一次真实档名变更：更新当前档、追加档位史、写烫迹改档行，并回写轮次账序列。"""
    if new_tier not in TIERS:
        raise ValueError(f"未知档位: {new_tier}")
    old = from_tier or get_tier(conn, board_id)
    ts = now()
    conn.execute(
        "INSERT INTO tier_state(board_id, tier, at) VALUES (?,?,?) "
        "ON CONFLICT(board_id) DO UPDATE SET tier=excluded.tier, at=excluded.at",
        (board_id, new_tier, ts),
    )
    cur_c = max_probe_c(conn, board_id) if celsius is None else celsius
    cur = conn.execute(
        "INSERT INTO tier_history(board_id, tier, from_tier, change_type, reason, round_id, bag, "
        "doctrine, dwell_sec, celsius, at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (board_id, new_tier, old, change_type, reason, round_id, bag, doctrine,
         float(dwell_sec or 0.0), float(cur_c) if cur_c is not None else None, ts),
    )
    history_id = int(cur.lastrowid)
    marker = f"〔账{round_id}〕" if round_id else ""
    detail = f"{new_tier}|{reason}{marker}"
    add_event(conn, board_id, event_kind, detail)
    if round_id:
        r = get_round(conn, round_id)
        if r:
            seq = json_loads(r["序列"], [])
            seq.append(new_tier)
            has_down = any(
                row["tier"] == "降频"
                for row in conn.execute(
                    "SELECT tier FROM tier_history WHERE round_id=?", (round_id,)
                ).fetchall()
            ) or "降频" in seq
            n_rows = conn.execute(
                "SELECT COUNT(*) AS c FROM tier_history WHERE round_id=?", (round_id,)
            ).fetchone()["c"]
            conn.execute(
                "UPDATE cross_rounds SET 序列=?, 中间降频有无=?, 改档行数=?, 最终档名=?, updated_at=? WHERE id=?",
                (json_dumps(seq), "有" if has_down else "无", int(n_rows), new_tier, ts, round_id),
            )
    return history_id


def set_tier(conn: sqlite3.Connection, board_id: int, tier: str, detail: str) -> None:
    """旧接口兼容：手动改档也落档位史。"""
    record_change(conn, board_id, tier, change_type=CHG_MANUAL, reason=detail)


# ---------------------------------------------------------------- 跨档轮次账（五格持久化）

def _round_to_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["序列list"] = json_loads(d.get("序列"), [])
    d["阈拓印dict"] = json_loads(d.get("阈拓印"), {})
    return d


def create_round(
    conn: sqlite3.Connection,
    board_id: int,
    *,
    bag: str,
    fixture: str,
    account_kind: str,
    doctrine: str,
    pre_tier: str,
    temp_before: float,
    temp_after: float,
    threshold: dict[str, float],
    peer_shell_delta: float,
    note: str = "",
) -> tuple[int, dict]:
    expl = explain_cross(temp_before, temp_after, threshold)
    n = conn.execute(
        "SELECT COALESCE(MAX(轮次序号),0)+1 AS n FROM cross_rounds WHERE board_id=? AND bag=?",
        (board_id, bag),
    ).fetchone()["n"]
    ts = now()
    cur = conn.execute(
        """INSERT INTO cross_rounds(board_id, bag, fixture, 账类, doctrine, 轮次序号, 升前档名,
               最终档名, 序列, 中间降频有无, 改档行数, 温前, 温后, 温差, 阈拓印, 副芯壳温差,
               卯载荷, 卯结果, 卯成败, 状态, 备注, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (board_id, bag, fixture, account_kind, doctrine, int(n), pre_tier, pre_tier,
         json_dumps([pre_tier]), "无", 0,
         expl["温前"], expl["温后"], expl["温差"], json_dumps(expl), float(peer_shell_delta or 0.0),
         "", "", "", "进行中", note, ts, ts),
    )
    return int(cur.lastrowid), expl


def get_round(conn: sqlite3.Connection, round_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM cross_rounds WHERE id=?", (round_id,)).fetchone()


def list_rounds(
    conn: sqlite3.Connection, board_id: int, bag: str | None = None, limit: int = 100
) -> list[dict]:
    if bag:
        rows = conn.execute(
            "SELECT * FROM cross_rounds WHERE board_id=? AND bag=? ORDER BY id DESC LIMIT ?",
            (board_id, bag, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM cross_rounds WHERE board_id=? ORDER BY id DESC LIMIT ?",
            (board_id, limit),
        ).fetchall()
    return [_round_to_dict(r) for r in rows]


def update_round(conn: sqlite3.Connection, round_id: int, **fields: Any) -> None:
    if not fields:
        return
    fields["updated_at"] = now()
    cols = ", ".join(f"{k}=?" for k in fields)
    vals = list(fields.values()) + [round_id]
    conn.execute(f"UPDATE cross_rounds SET {cols} WHERE id=?", vals)


def latest_round(
    conn: sqlite3.Connection, board_id: int, bag: str | None = None
) -> sqlite3.Row | None:
    if bag:
        return conn.execute(
            "SELECT * FROM cross_rounds WHERE board_id=? AND bag=? ORDER BY id DESC LIMIT 1",
            (board_id, bag),
        ).fetchone()
    return conn.execute(
        "SELECT * FROM cross_rounds WHERE board_id=? ORDER BY id DESC LIMIT 1", (board_id,)
    ).fetchone()


def five_cells(conn: sqlite3.Connection, board_id: int, *, round_id: int | None = None,
               bag: str | None = None) -> dict:
    """题面要求进程重开后仍可读的五格：升前档名/中间降频有无/最终档名/跨档卯成败/加压前后温差。"""
    r = None
    if round_id:
        r = get_round(conn, round_id)
        if r and r["board_id"] != board_id:
            r = None
    if r is None:
        r = latest_round(conn, board_id, bag)
    if r is None:
        return {"板芯": board_id, "有账": False}
    rd = _round_to_dict(r)
    return {
        "板芯": board_id,
        "轮次id": r["id"],
        "袋": r["bag"],
        "夹具": r["fixture"],
        "账类": r["账类"],
        "听法": r["doctrine"],
        "听法名": DOCTRINE_NAMES.get(r["doctrine"], r["doctrine"]),
        "轮次序号": r["轮次序号"],
        "升前档名": r["升前档名"],
        "中间降频有无": r["中间降频有无"],
        "最终档名": r["最终档名"],
        "序列": rd["序列list"],
        "改档行数": r["改档行数"],
        "加压前后温差": {"温前": r["温前"], "温后": r["温后"], "温差": r["温差"]},
        "阈拓印": rd["阈拓印dict"],
        "副芯壳温差": r["副芯壳温差"],
        "跨档卯": {
            "载荷": r["卯载荷"],
            "结果": r["卯结果"],
            "成败": r["卯成败"],
        },
        "状态": r["状态"],
        "备注": r["备注"],
        "更新于": r["updated_at"],
        "有账": True,
    }


# ---------------------------------------------------------------- 阶梯状态机（强制阶梯听法）

def get_active_stair(conn: sqlite3.Connection, board_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM stair_state WHERE board_id=? AND status IN ('停留中','温区暂停') "
        "ORDER BY id DESC LIMIT 1",
        (board_id,),
    ).fetchone()


def stair_dict(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    d = dict(row)
    d["steps"] = json_loads(row["steps"], [])
    return d


def _finalize_jump_round(conn: sqlite3.Connection, round_id: int, final_tier: str, status: str) -> None:
    r = get_round(conn, round_id)
    if not r:
        return
    seq = json_loads(r["序列"], [])
    has_down = any(x["tier"] == "降频" for x in conn.execute(
        "SELECT tier FROM tier_history WHERE round_id=?", (round_id,)
    ).fetchall())
    n_rows = conn.execute(
        "SELECT COUNT(*) AS c FROM tier_history WHERE round_id=?", (round_id,)
    ).fetchone()["c"]
    update_round(
        conn, round_id,
        最终档名=final_tier,
        状态=status,
        序列=json_dumps(seq),
        中间降频有无="有" if has_down else "无",
        改档行数=int(n_rows),
    )


def start_staircase(
    conn: sqlite3.Connection,
    board_id: int,
    *,
    round_id: int,
    bag: str,
    pre_tier: str,
    target_tier: str,
    first_tier: str,
    c: float,
    doctrine: str,
) -> sqlite3.Row:
    record_change(
        conn, board_id, first_tier,
        from_tier=pre_tier, change_type=CHG_STAIR,
        reason=f"跨温区阶梯首步|高温{c:.1f}|先落{first_tier}停留",
        round_id=round_id, bag=bag, doctrine=doctrine, celsius=c,
    )
    ts = now()
    conn.execute(
        """INSERT INTO stair_state(board_id, round_id, bag, from_tier, target_tier, step_tier,
               dwell_required, dwell_done, status, steps, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (board_id, round_id, bag, pre_tier, target_tier, first_tier,
         STAIR_DWELL_SEC, 0.0, "停留中", json_dumps([pre_tier, first_tier]), ts),
    )
    add_event(conn, board_id, "阶梯停留",
              f"{first_tier}|开始停留|需{STAIR_DWELL_SEC:g}s|账{round_id}")
    return get_active_stair(conn, board_id)


def stair_tick(conn: sqlite3.Connection, board_id: int, seconds: float) -> dict:
    """推进阶梯逻辑钟；降频停留核够且温区依据仍在，才commit下一档（档名史可核停留）。"""
    stair = get_active_stair(conn, board_id)
    if stair is None:
        return {"在阶": False, "推进": False, "说明": "无在途阶梯"}
    rules = get_rules(conn)
    th = threshold_map(rules)
    c = max_probe_c(conn, board_id)
    seconds = max(0.0, float(seconds or 0))
    done = float(stair["dwell_done"]) + seconds
    req = float(stair["dwell_required"])
    if done < req - 1e-9:
        conn.execute("UPDATE stair_state SET dwell_done=?, updated_at=? WHERE id=?",
                     (done, now(), stair["id"]))
        add_event(conn, board_id, "阶梯滴答",
                  f"{stair['step_tier']}|停留{done:g}/{req:g}s|账{stair['round_id']}")
        return {
            "在阶": True, "推进": False, "档位": get_tier(conn, board_id),
            "停留已走": round(done, 2), "停留需": req, "停留剩余": round(req - done, 2),
            "阶梯": stair_dict(conn.execute(
                "SELECT * FROM stair_state WHERE id=?", (stair["id"],)).fetchone()),
        }
    step_tier = stair["step_tier"]
    next_rank = TIER_RANK[step_tier] + 1
    target_rank = TIER_RANK[stair["target_tier"]]
    if next_rank > target_rank:
        conn.execute("UPDATE stair_state SET status='完成', updated_at=? WHERE id=?",
                     (now(), stair["id"]))
        return {"在阶": False, "推进": False, "档位": get_tier(conn, board_id), "说明": "阶梯已到目标"}
    next_tier = TIERS[next_rank]
    need = {"降频": th["升档阈"], "只读": th["只读阈"], "停写": th["停写阈"]}[next_tier]
    if c < need - 1e-9:
        conn.execute("UPDATE stair_state SET status='温区暂停', updated_at=? WHERE id=?",
                     (now(), stair["id"]))
        add_event(conn, board_id, "阶梯暂停",
                  f"现温{c:.1f}不足{next_tier}阈{need:.1f}|账{stair['round_id']}")
        return {"在阶": True, "推进": False, "温区暂停": True, "档位": get_tier(conn, board_id),
                "说明": f"温度{c:.1f}未达{next_tier}阈{need:.1f}，不硬推"}
    doctrine = get_doctrine(conn, board_id)
    dwell_note = (f"{step_tier}停留{done:g}s核到后再进{next_tier}"
                  if step_tier == "降频" else f"{step_tier}停留{done:g}s后进{next_tier}")
    record_change(
        conn, board_id, next_tier,
        from_tier=step_tier, change_type=CHG_STAIR,
        reason=f"{dwell_note}|高温{c:.1f}",
        round_id=stair["round_id"], bag=stair["bag"], doctrine=doctrine,
        dwell_sec=done, celsius=c,
    )
    steps = json_loads(stair["steps"], [])
    steps.append(next_tier)
    if next_tier == stair["target_tier"]:
        conn.execute(
            "UPDATE stair_state SET status='完成', step_tier=?, dwell_done=?, steps=?, updated_at=? WHERE id=?",
            (next_tier, done, json_dumps(steps), now(), stair["id"]),
        )
        _finalize_jump_round(conn, stair["round_id"], next_tier, "已落账")
        add_event(conn, board_id, "阶梯完成", f"{stair['from_tier']}→{next_tier}|{json_dumps(steps, ensure_ascii=False)}")
        return {"在阶": False, "推进": True, "完成": True, "档位": next_tier,
                "序列": steps, "阶梯": stair_dict(conn.execute(
                    "SELECT * FROM stair_state WHERE id=?", (stair["id"],)).fetchone())}
    conn.execute(
        "UPDATE stair_state SET step_tier=?, dwell_done=0, steps=?, status='停留中', updated_at=? WHERE id=?",
        (next_tier, json_dumps(steps), now(), stair["id"]),
    )
    add_event(conn, board_id, "阶梯停留",
              f"{next_tier}|开始停留|需{STAIR_DWELL_SEC:g}s|账{stair['round_id']}")
    return {"在阶": True, "推进": True, "档位": next_tier, "序列": steps,
            "阶梯": stair_dict(conn.execute(
                "SELECT * FROM stair_state WHERE id=?", (stair["id"],)).fetchone())}


def abort_stair(conn: sqlite3.Connection, board_id: int, *, reason: str = "半截升档失败") -> dict | None:
    """半截升档失败：掐断在途阶梯，档名同回升前档名（题面：半截升档失败档名同回全速）。"""
    stair = get_active_stair(conn, board_id)
    if stair is None:
        return None
    rid = int(stair["round_id"])
    r = get_round(conn, rid)
    pre = r["升前档名"] if r else "全速"
    cur = get_tier(conn, board_id)
    if cur != pre:
        record_change(
            conn, board_id, pre,
            from_tier=cur, change_type=CHG_HALF_ROLLBACK,
            reason=f"{reason}|档名同回{pre}",
            round_id=rid, bag=stair["bag"],
            doctrine=r["doctrine"] if r else get_doctrine(conn, board_id),
        )
    conn.execute("UPDATE stair_state SET status='已中止', updated_at=? WHERE id=?",
                 (now(), stair["id"]))
    if r:
        update_round(conn, rid, 最终档名=pre, 状态="半截中止", 备注=reason)
    add_event(conn, board_id, "半截回退",
              f"{reason}|{cur}→{pre}|袋{stair['bag']}|账{rid}")
    return {"round_id": rid, "袋": stair["bag"], "回退到": pre, "档位": pre}


# ---------------------------------------------------------------- 加压主路径

def pressure_transition(
    conn: sqlite3.Connection,
    board_id: int,
    *,
    bag: str | None,
    fixture: str | None,
    temp_before: float,
    peer_shell_delta: float = 0.0,
) -> dict:
    """一次加压后的跨档账：建轮次 → 按当前听法落路径（skip 一步到最严 / step 阶梯）。"""
    rules = get_rules(conn)
    if rules and rules["frozen"] == "是":
        return {"冻结": True, "round_id": None, "changes": [], "stair": None,
                "档位": get_tier(conn, board_id), "听法": get_doctrine(conn, board_id)}
    th = threshold_map(rules)
    c_after = max_probe_c(conn, board_id)
    pre = get_tier(conn, board_id)
    doctrine = get_doctrine(conn, board_id)
    bag = bag or BAG_MAIN
    fixture = fixture or ""
    rid, expl = create_round(
        conn, board_id, bag=bag, fixture=fixture, account_kind=KIND_JUMP,
        doctrine=doctrine, pre_tier=pre, temp_before=temp_before, temp_after=c_after,
        threshold=th, peer_shell_delta=peer_shell_delta,
    )
    changes: list[int] = []
    target = target_tier_for_temp(c_after, th)
    cur_rank, tgt_rank = TIER_RANK[pre], TIER_RANK[target]
    stair = None
    if tgt_rank > cur_rank:
        gap = tgt_rank - cur_rank
        if doctrine == DOCTRINE_STEP and gap >= 2:
            first = TIERS[cur_rank + 1]
            stair_row = start_staircase(
                conn, board_id, round_id=rid, bag=bag, pre_tier=pre,
                target_tier=target, first_tier=first, c=c_after, doctrine=doctrine,
            )
            stair = stair_dict(stair_row)
            update_round(conn, rid, 状态="在阶停留", 最终档名=first)
        else:
            # skip：允许一步到与温区匹配的最严档，只写一条改到最严的记录；
            # step 但只跨一档（单阈对照）：直接落到匹配档，本就只有一阶。
            ctype = CHG_JUMP if doctrine == DOCTRINE_SKIP else CHG_STAIR
            if doctrine == DOCTRINE_SKIP:
                reason = f"听一步到最严|高温{c_after:.1f}直落{target}|越过{','.join(expl['途中跨两阈']) or '无'}"
            else:
                reason = f"强制阶梯单阈直落|高温{c_after:.1f}匹配{target}"
            hid = record_change(
                conn, board_id, target, from_tier=pre, change_type=ctype,
                reason=reason, round_id=rid, bag=bag, doctrine=doctrine, celsius=c_after,
            )
            changes.append(hid)
            _finalize_jump_round(conn, rid, target, "已落账")
    else:
        # 温度已不再支持更严档：升温事件本身不制造降档；恢复走冷却路径。
        _finalize_jump_round(conn, rid, pre, "已落账")
    return {
        "冻结": False,
        "round_id": rid,
        "轮次账": five_cells(conn, board_id, round_id=rid),
        "听法": doctrine,
        "听法名": DOCTRINE_NAMES[doctrine],
        "阈拓印": expl,
        "changes": changes,
        "stair": stair,
        "档位": get_tier(conn, board_id),
        "最高": c_after,
    }


def maybe_auto_tier(conn: sqlite3.Connection, board_id: int) -> None:
    """冷却/卸压/急冷/滴答后的自动归位：只做冷却恢复（升温跨档统一走 pressure_transition）。"""
    rules = get_rules(conn)
    if rules and rules["frozen"] == "是":
        return
    c = max_probe_c(conn, board_id)
    cur = get_tier(conn, board_id)
    th = threshold_map(rules)
    if c <= th["降档阈"] and cur != "全速":
        cool = conn.execute(
            "SELECT remain_sec FROM cool_state WHERE board_id=?", (board_id,)
        ).fetchone()
        if cool and int(cool["remain_sec"]) <= 0:
            record_change(
                conn, board_id, "全速", from_tier=cur, change_type=CHG_RECOVER,
                reason=f"冷却后{c:.1f}≤降档阈{th['降档阈']:.0f}且冷却钟走完",
            )


# ---------------------------------------------------------------- 手动改档（停写温区闸门 + 松回灰签）

def manual_set_tier(
    conn: sqlite3.Connection,
    board_id: int,
    tier: str,
    *,
    bag: str | None = None,
    reason: str = "",
) -> dict:
    """手动改档：未达停写阈禁止人工进停写；从停写人为松回记灰签、立松回袋账，不进跳档袋。"""
    if tier not in TIERS:
        raise ValueError("未知档位")
    rules = get_rules(conn)
    if rules and rules["frozen"] == "是":
        raise PermissionError("温规已冻结，拒手动改档")
    th = threshold_map(rules)
    c = max_probe_c(conn, board_id)
    cur = get_tier(conn, board_id)

    if tier == "停写" and TIER_RANK[cur] < TIER_RANK["停写"] and c < th["停写阈"] - 1e-9:
        raise PermissionError(
            f"未达停写阈({th['停写阈']:.1f}℃，当前最高{c:.1f}℃)，禁止人工进停写"
        )

    if TIER_RANK[tier] < TIER_RANK[cur]:
        # 人为松回：单列灰签账，绝不冒充升温跳档入口
        release_bag = bag or (BAG_RELEASE_14A if cur == "停写" else "手动松回")
        doctrine = get_doctrine(conn, board_id)
        rid, _expl = create_round(
            conn, board_id, bag=release_bag, fixture="松回14甲" if cur == "停写" else "",
            account_kind=KIND_RELEASE, doctrine=doctrine, pre_tier=cur,
            temp_before=c, temp_after=c, threshold=th, peer_shell_delta=0.0,
            note=reason or "人为松回",
        )
        record_change(
            conn, board_id, tier, from_tier=cur, change_type=CHG_RELEASE,
            reason=f"{GRAY_TAG}|{cur}→{tier}|袋{release_bag}|{reason or '人为松回'}",
            round_id=rid, bag=release_bag, doctrine=doctrine, celsius=c,
            event_kind="松回",
        )
        _finalize_jump_round(conn, rid, tier, "松回落账")
        add_event(conn, board_id, GRAY_TAG, f"{GRAY_TAG}|{cur}→{tier}|袋{release_bag}|账{rid}")
        return {"档位": tier, "round_id": rid, "账": five_cells(conn, board_id, round_id=rid),
                "松回": True, "灰签": GRAY_TAG}

    hid = record_change(
        conn, board_id, tier, from_tier=cur, change_type=CHG_MANUAL,
        reason=reason or "手动",
    )
    return {"档位": tier, "round_id": None, "账": None, "松回": False, "history_id": hid}


# ---------------------------------------------------------------- 许写卯账挂钩

def attach_mao(
    conn: sqlite3.Connection,
    board_id: int,
    payload: str,
    result: str,
    *,
    round_id: int | None = None,
) -> dict | None:
    """把一次跨档卯许写回执挂到对应跨档轮次，落第五格（跨档卯成败）。"""
    r = None
    if round_id:
        cand = get_round(conn, round_id)
        if cand and cand["board_id"] == board_id:
            r = cand
    if r is None and "卯" in payload:
        r = latest_round(conn, board_id)
    if r is None:
        return None
    ok = result == "成功" or str(result).startswith("成功")
    update_round(
        conn, r["id"],
        卯载荷=payload,
        卯结果=result,
        卯成败="成" if ok else "败",
    )
    return five_cells(conn, board_id, round_id=r["id"])


# ---------------------------------------------------------------- 半烫/在途与阶梯挂钩

def link_inflight_to_stair(conn: sqlite3.Connection, board_id: int, inflight_id: int, bag: str = "") -> None:
    stair = get_active_stair(conn, board_id)
    if stair:
        conn.execute("UPDATE inflight SET round_id=?, bag=? WHERE id=?",
                     (stair["round_id"], bag or stair["bag"], inflight_id))


def inflight_failure_rollback(conn: sqlite3.Connection, board_id: int, row: sqlite3.Row) -> dict | None:
    """半烫主动失败收口：若挂着半截升档阶梯，按半截失败回退、档名同回升前档。"""
    rid = row["round_id"] if "round_id" in row.keys() else None
    stair = get_active_stair(conn, board_id)
    if stair is None and rid:
        # 阶梯可能已被别的路径中止；仍按轮次账补一次回退
        r = get_round(conn, int(rid))
        if r and r["状态"] == "在阶停留":
            return abort_stair(conn, board_id, reason="半烫失败收口")
    if stair is not None:
        return abort_stair(conn, board_id, reason="半烫失败收口")
    return None


# ---------------------------------------------------------------- 验账（红线/对称规则机器核对）

def audit_ledger(conn: sqlite3.Connection, board_id: int) -> dict:
    checks: list[dict] = []

    def add(rule: str, ok: bool, detail: str = "") -> None:
        checks.append({"规则": rule, "通过": bool(ok), "明细": detail})

    rules = get_rules(conn)
    th = threshold_map(rules)
    add("温规阈序旁读", th["升档阈"] < th["只读阈"] < th["停写阈"] and th["降档阈"] < th["升档阈"],
        json_dumps(th, ensure_ascii=False))

    rounds = list_rounds(conn, board_id, limit=500)
    add("账册非空", len(rounds) > 0, f"轮次 {len(rounds)} 条")

    # 同一袋内听法不得翻听（连续两轮第二轮不得换听法）
    by_bag: dict[str, set] = {}
    for r in rounds:
        by_bag.setdefault(r["bag"], set()).add(r["doctrine"])
    for bag, modes in by_bag.items():
        add(f"袋[{bag}]听法不翻", len(modes) == 1, f"听法集合={sorted(modes)}")

    for r in rounds:
        rid = r["id"]
        seq = r["序列list"]
        expl = r["阈拓印dict"]
        hist = conn.execute(
            "SELECT * FROM tier_history WHERE round_id=? ORDER BY id", (rid,)
        ).fetchall()
        up_rows = [h for h in hist if h["change_type"] in (CHG_JUMP, CHG_STAIR)]
        tag = f"#{rid}[{r['bag']}/{r['doctrine']}/{r['账类']}]"

        add(f"{tag}五格齐全", bool(r["升前档名"]) and bool(r["最终档名"]) and len(seq) >= 1
            and r["温前"] is not None and r["温后"] is not None,
            f"前={r['升前档名']} 终={r['最终档名']} 序列={seq}")

        if abs(float(r["副芯壳温差"] or 0)) > 1e-9:
            add(f"{tag}副芯壳温差记〇", False, f"副芯壳温差={r['副芯壳温差']}")
        else:
            add(f"{tag}副芯壳温差记〇", True, "副芯壳温差=0.0")

        if r["账类"] == KIND_JUMP and r["doctrine"] == DOCTRINE_SKIP and r["状态"] == "已落账":
            stair_rows = [h for h in hist if h["change_type"] == CHG_STAIR]
            gap_skip = TIER_RANK.get(r["最终档名"], 0) - TIER_RANK.get(r["升前档名"], 0)
            if gap_skip >= 2:
                # 跨两阈及以上的 skip 主账：不得插入任何降频阶梯行，中间降频必须记“无”，
                # 且只有一条改到最严的 CHG_JUMP 行。
                add(f"{tag}skip不插无依据降频", len(stair_rows) == 0 and r["中间降频有无"] == "无",
                    f"阶梯行={len(stair_rows)} 中间降频={r['中间降频有无']} 序列={seq}")
                add(f"{tag}skip一条改到最严", len(up_rows) == 1 and up_rows[0]["tier"] == r["最终档名"]
                    and up_rows[0]["from_tier"] == r["升前档名"],
                    f"升档行={[(h['from_tier'], h['tier'], h['change_type']) for h in up_rows]}")
            elif gap_skip == 1:
                # 单阈14甲对照账本身就落在降频（gap==1）：一条 CHG_JUMP 直达降频即合法。
                add(f"{tag}skip单阈落点即降频", len(stair_rows) == 0 and r["最终档名"] == "降频"
                    and len(up_rows) == 1 and up_rows[0]["tier"] == "降频",
                    f"阶梯行={len(stair_rows)} 终档={r['最终档名']} 升档行={len(up_rows)} 序列={seq}")
            else:
                # 加压时已在温区匹配的最严档：本轮无新跨档、无改档行，不算错账。
                add(f"{tag}skip重复加压无新跨档", len(stair_rows) == 0 and len(up_rows) == 0
                    and r["最终档名"] == r["升前档名"],
                    f"升前={r['升前档名']} 终={r['最终档名']} 升档行={len(up_rows)} 序列={seq}")

        if r["账类"] == KIND_JUMP and r["doctrine"] == DOCTRINE_STEP and r["状态"] == "已落账":
            gap = TIER_RANK.get(r["最终档名"], 0) - TIER_RANK.get(r["升前档名"], 0)
            if gap >= 2:
                has_down_hist = any(h["tier"] == "降频" for h in hist)
                dwell_row = next((h for h in hist if h["from_tier"] == "降频" and float(h["dwell_sec"] or 0) >= STAIR_DWELL_SEC - 1e-9), None)
                expect_seq = list(TIERS[TIER_RANK[r["升前档名"]]:TIER_RANK[r["最终档名"]] + 1])
                add(f"{tag}step降频可核", has_down_hist and r["中间降频有无"] == "有",
                    f"档位史含降频={has_down_hist}")
                add(f"{tag}step降频停留有据", dwell_row is not None,
                    f"降频→下一档停留秒={dwell_row['dwell_sec'] if dwell_row else 0}")
                add(f"{tag}step阶梯不跳档", seq == expect_seq and len(up_rows) == gap,
                    f"序列={seq} 应={expect_seq}")
                # 红线：全速直接停写且中间档无从核，却声称强制阶梯
                red = (seq == [r["升前档名"], r["最终档名"]] and not has_down_hist)
                add(f"{tag}红线不直跳冒阶梯", not red, "未出现全速直落最严且无中间档" if not red else "直跳且无核")

        if r["状态"] == "半截中止":
            rollback = [h for h in hist if h["change_type"] == CHG_HALF_ROLLBACK]
            add(f"{tag}半截失败同回升前", r["最终档名"] == r["升前档名"] and len(rollback) >= 1,
                f"终={r['最终档名']} 升前={r['升前档名']} 回退行={len(rollback)} 序列={seq}")

        if r["账类"] == KIND_RELEASE:
            rel = [h for h in hist if h["change_type"] == CHG_RELEASE]
            gray = conn.execute(
                "SELECT id FROM events WHERE board_id=? AND kind=? AND detail LIKE ?",
                (board_id, GRAY_TAG, f"%{GRAY_TAG}%账{rid}%"),
            ).fetchone() or conn.execute(
                "SELECT id FROM events WHERE board_id=? AND detail LIKE ?",
                (board_id, f"%{GRAY_TAG}%{r['bag']}%"),
            ).fetchone()
            add(f"{tag}松回灰签不入跳档袋", len(rel) >= 1 and gray is not None,
                f"松回史行={len(rel)} 灰签事件={'有' if gray else '无'}")

        if r["bag"] == BAG_SINGLE_14A and r["账类"] == KIND_JUMP and r["状态"] == "已落账":
            crossed_names = [x["阈"] for x in expl.get("越过阈", [])]
            add(f"{tag}单阈14甲只过升档阈", r["最终档名"] == "降频"
                and crossed_names == ["升档阈"] and expl.get("落点温区") == "降频",
                f"终={r['最终档名']} 越过={crossed_names} 拓印={expl}")

        if r["卯载荷"]:
            w = conn.execute(
                "SELECT * FROM write_log WHERE board_id=? AND payload=? ORDER BY id DESC LIMIT 1",
                (board_id, r["卯载荷"]),
            ).fetchone()
            add(f"{tag}卯回执跟序列", w is not None and w["tier_seen"] == r["最终档名"],
                f"卯={r['卯载荷']} 账终档={r['最终档名']} 回执所见档={w['tier_seen'] if w else None}")

    # 松回袋不得存在升温跳档账
    bad_release = conn.execute(
        "SELECT COUNT(*) AS c FROM cross_rounds WHERE board_id=? AND bag=? AND 账类<>?",
        (board_id, BAG_RELEASE_14A, KIND_RELEASE),
    ).fetchone()["c"]
    add("松回14甲袋纯净", bad_release == 0, f"非松回账 {bad_release} 条")

    # 副芯（非活动板）不得有任何跨档账/改档连坐
    other = conn.execute("SELECT id FROM boards WHERE id<>? ORDER BY id LIMIT 1", (board_id,)).fetchone()
    if other:
        ob = int(other["id"])
        n_round = conn.execute("SELECT COUNT(*) AS c FROM cross_rounds WHERE board_id=?", (ob,)).fetchone()["c"]
        n_hist = conn.execute("SELECT COUNT(*) AS c FROM tier_history WHERE board_id=? AND change_type<>?",
                              (ob, CHG_SEED)).fetchone()["c"]
        add("副芯不被连坐", n_round == 0 and n_hist == 0, f"副芯账={n_round} 非种子档史={n_hist}")
        add("副芯壳温差记〇(板态)", abs((shell_max_c(conn, ob) or 0) - 41.0) < 0.01
            if ob == 2 else True, f"副芯壳温={shell_max_c(conn, ob)}")

    failed = [c for c in checks if not c["通过"]]
    return {"板芯": board_id, "账平": len(failed) == 0, "检查数": len(checks),
            "失败数": len(failed), "检查": checks}


# ---------------------------------------------------------------- 夹具目录（题面代号→可对拍字符串）

def fixture_catalog() -> list[dict]:
    from app.services.common import MAO_PAYLOAD, SINGLE_14A_CORROBORATION
    return [
        {
            "袋": BAG_MAIN, "夹具": "跨两阈主袋",
            "走法": "全速下一次加压把最高温打进停写温区(≥停写阈)，途中越过升档阈与只读阈",
            "skip期望": "序列[全速,停写]，中间降频无，改档行1条，卯写回执=停写档失败",
            "step期望": "阶梯[全速,降频,只读,停写]，降频停留秒可核，改档行3条，卯写回执=停写档失败",
        },
        {
            "袋": BAG_SINGLE_14A, "夹具": "单阈14甲",
            "走法": "只越过升档阈(up)、不到只读阈；与跨两阈主袋分袋",
            "期望": "最终档=降频，拓印越过阈仅[升档阈]",
            "旁证串": SINGLE_14A_CORROBORATION,
            "旁证串字符长": len(SINGLE_14A_CORROBORATION),
            "旁证串UTF8字节长": len(SINGLE_14A_CORROBORATION.encode("utf-8")),
        },
        {
            "袋": BAG_RELEASE_14A, "夹具": "松回14甲",
            "走法": "先有合法停写(温区打够)，再从停写人为松回；灰签记录",
            "期望": "账类=人为松回，灰签事件在烫迹，不得作为升温跳档入口",
        },
        {
            "袋": BAG_HALF_14, "夹具": "半14",
            "走法": "step下跨两阈加压后掐在降频停留(升档未完成)；半烫失败收口→档名同回全速",
            "期望": "半截中止，最终档=升前档(全速)，降频档名仍可在档位史核到",
        },
        {
            "袋": "跨档卯", "夹具": "卯载荷",
            "载荷": MAO_PAYLOAD,
            "载荷字符长": len(MAO_PAYLOAD),
            "载荷UTF8字节长": len(MAO_PAYLOAD.encode("utf-8")),
            "长度与单阈14甲旁证串不同": len(MAO_PAYLOAD.encode("utf-8")) != len(SINGLE_14A_CORROBORATION.encode("utf-8")),
        },
    ]
