from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.db import db
from app.services.common import now, row_dict
from app.services import thermal as th

router = APIRouter()


class WriteIn(BaseModel):
    payload: str = Field(min_length=1, max_length=64)
    bag: str | None = None
    round_id: int | None = None


class LoadIn(BaseModel):
    delta_c: float = 8.0
    bag: str | None = None
    fixture: str | None = None


class CoolTickIn(BaseModel):
    seconds: int = 5


class RulesIn(BaseModel):
    up_celsius: float | None = None
    down_celsius: float | None = None
    cool_seconds: int | None = None
    write_cost: int | None = None
    frozen: str | None = None
    read_only_celsius: float | None = None
    stop_write_celsius: float | None = None


class TierIn(BaseModel):
    tier: str
    bag: str | None = None
    reason: str | None = None


class BoardIn(BaseModel):
    board_id: int


class InflightIn(BaseModel):
    payload: str = Field(min_length=1, max_length=64)
    bag: str | None = None


class InflightFinishIn(BaseModel):
    id: int
    success: bool = True


def _resolve_bid(conn, board_id: int | None) -> int:
    if board_id is not None:
        if not conn.execute("SELECT id FROM boards WHERE id=?", (board_id,)).fetchone():
            raise HTTPException(404, "板芯不存在")
        return int(board_id)
    return th.active_board_id(conn)


@router.get("/探温")
def list_probes(board_id: int | None = None):
    with db() as conn:
        bid = _resolve_bid(conn, board_id)
        rows = conn.execute(
            "SELECT * FROM probes WHERE board_id=? ORDER BY id", (bid,)
        ).fetchall()
        return {"板芯": bid, "探头": [row_dict(r) for r in rows], "最高": th.max_probe_c(conn, bid)}


@router.get("/档位")
def get_tier(board_id: int | None = None):
    with db() as conn:
        bid = _resolve_bid(conn, board_id)
        return {"板芯": bid, "档位": th.get_tier(conn, bid), "听法": th.get_doctrine(conn, bid)}


@router.get("/档位/史")
def tier_history(board_id: int | None = None, limit: int = 100):
    with db() as conn:
        bid = _resolve_bid(conn, board_id)
        rows = conn.execute(
            "SELECT * FROM tier_history WHERE board_id=? ORDER BY id DESC LIMIT ?",
            (bid, min(max(limit, 1), 500)),
        ).fetchall()
        return {"板芯": bid, "档位史": [row_dict(r) for r in rows]}


@router.post("/档位/手动")
def set_tier_manual(body: TierIn):
    with db() as conn:
        bid = th.active_board_id(conn)
        try:
            out = th.manual_set_tier(
                conn, bid, body.tier, bag=body.bag, reason=body.reason or ""
            )
        except PermissionError as e:
            raise HTTPException(400, str(e))
        except ValueError as e:
            raise HTTPException(400, str(e))
        th.refresh_verify(conn, bid)
        return {
            "板芯": bid,
            "档位": body.tier,
            "松回": bool(out.get("松回")),
            "灰签": out.get("灰签"),
            "账": out.get("账"),
        }


@router.get("/许写")
def list_writes(board_id: int | None = None):
    with db() as conn:
        bid = _resolve_bid(conn, board_id)
        rows = conn.execute(
            "SELECT * FROM write_log WHERE board_id=? ORDER BY id DESC LIMIT 30", (bid,)
        ).fetchall()
        kv = conn.execute(
            "SELECT key, value FROM store_kv WHERE board_id=?", (bid,)
        ).fetchall()
        return {"板芯": bid, "回执": [row_dict(r) for r in rows], "落点": [row_dict(r) for r in kv]}


@router.post("/许写")
def do_write(body: WriteIn):
    with db() as conn:
        bid = th.active_board_id(conn)
        tier = th.get_tier(conn, bid)
        left, _cap = th.get_budget(conn, bid)
        rules = th.get_rules(conn)
        cost = int(rules["write_cost"]) if rules else 5
        result = "成功"
        if tier == "停写":
            result = "失败:停写档"
        elif tier == "只读":
            result = "失败:只读档拒写"
        elif left < cost:
            result = "失败:预算不足"
        else:
            left2 = left - cost
            conn.execute(
                "UPDATE budget SET points_left=? WHERE board_id=?", (left2, bid)
            )
            conn.execute(
                "INSERT INTO store_kv(board_id, key, value) VALUES (?,?,?) "
                "ON CONFLICT(board_id, key) DO UPDATE SET value=excluded.value",
                (bid, "样本", body.payload),
            )
            left = left2
        conn.execute(
            "INSERT INTO write_log(board_id, payload, result, tier_seen, budget_after, at) "
            "VALUES (?,?,?,?,?,?)",
            (bid, body.payload, result, tier, left, now()),
        )
        th.add_event(conn, bid, "许写", f"{result}|{body.payload}")
        mao = th.attach_mao(conn, bid, body.payload, result, round_id=body.round_id)
        th.refresh_verify(conn, bid)
        return {"结果": result, "档位": tier, "预算余": left, "账": mao}


@router.get("/负载")
def list_load():
    with db() as conn:
        bid = th.active_board_id(conn)
        rows = conn.execute(
            "SELECT * FROM load_log WHERE board_id=? ORDER BY id DESC LIMIT 30", (bid,)
        ).fetchall()
        return {"板芯": bid, "记录": [row_dict(r) for r in rows]}


@router.post("/负载/加压")
def load_up(body: LoadIn):
    with db() as conn:
        bid = th.active_board_id(conn)
        delta = float(body.delta_c)
        # 加压前最高温拓印（五格之“加压前后温差”的前格）
        t_before = th.max_probe_c(conn, bid)
        peer = conn.execute(
            "SELECT id FROM boards WHERE id<>? ORDER BY id LIMIT 1", (bid,)
        ).fetchone()
        peer_bid = int(peer["id"]) if peer else None
        peer_before = th.shell_max_c(conn, peer_bid)
        conn.execute(
            "UPDATE probes SET celsius = celsius + ?, at=? WHERE board_id=? AND alive='是'",
            (delta, now(), bid),
        )
        conn.execute(
            "INSERT INTO load_log(board_id, action, delta_c, result, at) VALUES (?,?,?,?,?)",
            (bid, "加压", delta, "成功", now()),
        )
        th.add_event(conn, bid, "加压", f"+{delta}")
        peer_after = th.shell_max_c(conn, peer_bid)
        peer_delta = (peer_after - peer_before) if (
            peer_before is not None and peer_after is not None
        ) else 0.0
        cross = th.pressure_transition(
            conn, bid,
            bag=body.bag, fixture=body.fixture,
            temp_before=t_before, peer_shell_delta=peer_delta,
        )
        # 加热后启动冷却钟（与既有行为一致；阶梯定时器是独立逻辑钟）
        cool_sec = int(th.get_rules(conn)["cool_seconds"])
        conn.execute(
            "UPDATE cool_state SET remain_sec=? WHERE board_id=?", (cool_sec, bid)
        )
        th.refresh_verify(conn, bid)
        return {
            "最高": th.max_probe_c(conn, bid),
            "档位": th.get_tier(conn, bid),
            "加压前最高": round(t_before, 2),
            "加压Δ": delta,
            "跨档": cross,
        }


@router.post("/负载/卸压")
def load_down(body: LoadIn):
    with db() as conn:
        bid = th.active_board_id(conn)
        delta = abs(float(body.delta_c))
        conn.execute(
            "UPDATE probes SET celsius = MAX(20.0, celsius - ?), at=? WHERE board_id=? AND alive='是'",
            (delta, now(), bid),
        )
        conn.execute(
            "INSERT INTO load_log(board_id, action, delta_c, result, at) VALUES (?,?,?,?,?)",
            (bid, "卸压", -delta, "成功", now()),
        )
        th.add_event(conn, bid, "卸压", f"-{delta}")
        th.maybe_auto_tier(conn, bid)
        th.refresh_verify(conn, bid)
        return {"最高": th.max_probe_c(conn, bid), "档位": th.get_tier(conn, bid)}


@router.get("/冷却")
def get_cool():
    with db() as conn:
        bid = th.active_board_id(conn)
        row = conn.execute("SELECT * FROM cool_state WHERE board_id=?", (bid,)).fetchone()
        return {"板芯": bid, "冷却": row_dict(row)}


@router.post("/冷却/滴答")
def cool_tick(body: CoolTickIn):
    with db() as conn:
        bid = th.active_board_id(conn)
        row = conn.execute("SELECT remain_sec FROM cool_state WHERE board_id=?", (bid,)).fetchone()
        remain = max(0, int(row["remain_sec"]) - max(0, int(body.seconds)))
        conn.execute("UPDATE cool_state SET remain_sec=? WHERE board_id=?", (remain, bid))
        # also gently cool temperature
        conn.execute(
            "UPDATE probes SET celsius = MAX(20.0, celsius - ?), at=? WHERE board_id=? AND alive='是'",
            (max(1.0, body.seconds * 0.4), now(), bid),
        )
        th.maybe_auto_tier(conn, bid)
        th.add_event(conn, bid, "冷却滴答", f"剩余{remain}")
        th.refresh_verify(conn, bid)
        return {"剩余秒": remain, "档位": th.get_tier(conn, bid), "最高": th.max_probe_c(conn, bid)}


@router.get("/预算")
def get_budget():
    with db() as conn:
        bid = th.active_board_id(conn)
        left, cap = th.get_budget(conn, bid)
        return {"板芯": bid, "余量": left, "上限": cap}


@router.post("/预算/重置")
def reset_budget():
    with db() as conn:
        bid = th.active_board_id(conn)
        row = conn.execute("SELECT points_cap FROM budget WHERE board_id=?", (bid,)).fetchone()
        cap = int(row["points_cap"])
        conn.execute("UPDATE budget SET points_left=? WHERE board_id=?", (cap, bid))
        th.add_event(conn, bid, "预算重置", str(cap))
        th.refresh_verify(conn, bid)
        return {"余量": cap, "上限": cap}


@router.get("/板芯")
def list_boards():
    with db() as conn:
        rows = conn.execute("SELECT * FROM boards ORDER BY id").fetchall()
        out = []
        for r in rows:
            d = row_dict(r)
            d["档位"] = th.get_tier(conn, int(r["id"]))
            d["最高"] = th.max_probe_c(conn, int(r["id"]))
            d["壳温"] = th.shell_max_c(conn, int(r["id"]))
            out.append(d)
        return {"板芯": out}


@router.post("/板芯/切换")
def switch_board(body: BoardIn):
    with db() as conn:
        exists = conn.execute("SELECT id FROM boards WHERE id=?", (body.board_id,)).fetchone()
        if not exists:
            raise HTTPException(404, "板芯不存在")
        conn.execute("UPDATE boards SET active='否'")
        conn.execute("UPDATE boards SET active='是' WHERE id=?", (body.board_id,))
        th.add_event(conn, body.board_id, "切板芯", "")
        th.refresh_verify(conn, body.board_id)
        return {"当前": body.board_id}


@router.get("/温规")
def get_rules():
    with db() as conn:
        return {"温规": row_dict(th.get_rules(conn))}


@router.post("/温规")
def set_rules(body: RulesIn):
    with db() as conn:
        cur = th.get_rules(conn)
        if cur and cur["frozen"] == "是" and body.frozen != "否":
            # allow unfreeze
            if any(v is not None for v in (
                body.up_celsius, body.down_celsius, body.cool_seconds,
                body.write_cost, body.read_only_celsius, body.stop_write_celsius,
            )):
                raise HTTPException(400, "冻结中拒改阈值")
        fields = []
        vals = []
        for k in (
            "up_celsius", "down_celsius", "cool_seconds", "write_cost",
            "frozen", "read_only_celsius", "stop_write_celsius",
        ):
            v = getattr(body, k)
            if v is not None:
                fields.append(f"{k}=?")
                vals.append(v)
        if not fields:
            raise HTTPException(400, "无改动")
        # 阈值序校验：降档阈 < 升档阈 < 只读阈 < 停写阈（本拍只许旁读，不许靠改阈冒充跳档）
        up = float(body.up_celsius if body.up_celsius is not None else cur["up_celsius"])
        down = float(body.down_celsius if body.down_celsius is not None else cur["down_celsius"])
        ro = body.read_only_celsius
        sw = body.stop_write_celsius
        ro_eff = float(ro if ro is not None else (cur["read_only_celsius"] or up + 5))
        sw_eff = float(sw if sw is not None else (cur["stop_write_celsius"] or up + 15))
        if not (down < up < ro_eff < sw_eff):
            raise HTTPException(
                400,
                f"温规阈值须满足 降档阈({down}) < 升档阈({up}) < 只读阈({ro_eff}) < 停写阈({sw_eff})",
            )
        conn.execute(f"UPDATE rules SET {', '.join(fields)} WHERE id=1", vals)
        bid = th.active_board_id(conn)
        th.add_event(conn, bid, "改温规", ",".join(fields))
        th.refresh_verify(conn, bid)
        return {"温规": row_dict(th.get_rules(conn))}


@router.get("/烫迹")
def list_events(board_id: int | None = None):
    with db() as conn:
        bid = _resolve_bid(conn, board_id)
        rows = conn.execute(
            "SELECT * FROM events WHERE board_id=? ORDER BY id DESC LIMIT 50", (bid,)
        ).fetchall()
        return {"板芯": bid, "事件": [row_dict(r) for r in rows]}


@router.get("/半烫")
def list_inflight():
    with db() as conn:
        bid = th.active_board_id(conn)
        rows = conn.execute(
            "SELECT * FROM inflight WHERE board_id=? ORDER BY id DESC", (bid,)
        ).fetchall()
        return {"板芯": bid, "在途": [row_dict(r) for r in rows]}


@router.post("/半烫/开始")
def inflight_start(body: InflightIn):
    with db() as conn:
        bid = th.active_board_id(conn)
        tier = th.get_tier(conn, bid)
        cur = conn.execute(
            "SELECT id FROM inflight WHERE board_id=? AND state='在途' LIMIT 1", (bid,)
        ).fetchone()
        if cur:
            raise HTTPException(400, "已有半烫在途")
        ts = now()
        cur = conn.execute(
            "INSERT INTO inflight(board_id, payload, state, tier_at_start, at, bag) "
            "VALUES (?,?,?,?,?,?)",
            (bid, body.payload, "在途", tier, ts, body.bag or ""),
        )
        inflight_id = int(cur.lastrowid)
        th.add_event(conn, bid, "半烫开始", body.payload)
        # 若正掐在阶梯升档中途（半14），把在途与该轮次账挂钩
        th.link_inflight_to_stair(conn, bid, inflight_id, body.bag or "")
        th.refresh_verify(conn, bid)
        row = conn.execute("SELECT * FROM inflight WHERE id=?", (inflight_id,)).fetchone()
        return row_dict(row)


@router.post("/半烫/收口")
def inflight_finish(body: InflightFinishIn):
    with db() as conn:
        bid = th.active_board_id(conn)
        row = conn.execute("SELECT * FROM inflight WHERE id=?", (body.id,)).fetchone()
        if not row or row["board_id"] != bid:
            raise HTTPException(404, "半烫行不存在")
        if row["state"] != "在途":
            raise HTTPException(400, "非在途")
        tier_now = th.get_tier(conn, bid)
        rollback = None
        if body.success:
            # complete under current tier rules via write path semantics
            left, _ = th.get_budget(conn, bid)
            rules = th.get_rules(conn)
            cost = int(rules["write_cost"])
            if tier_now in ("只读", "停写"):
                state = "失败收口"
                detail = f"现档{tier_now}"
            elif left < cost:
                state = "失败收口"
                detail = "预算不足"
            else:
                conn.execute(
                    "UPDATE budget SET points_left=? WHERE board_id=?", (left - cost, bid)
                )
                conn.execute(
                    "INSERT INTO store_kv(board_id, key, value) VALUES (?,?,?) "
                    "ON CONFLICT(board_id, key) DO UPDATE SET value=excluded.value",
                    (bid, "样本", row["payload"]),
                )
                state = "成功收口"
                detail = f"起档{row['tier_at_start']}|现档{tier_now}"
        else:
            state = "回退"
            detail = "主动失败"
            # 半截升档失败：挂钩的阶梯中止，档名同回升前档（通常同回全速）
            rollback = th.inflight_failure_rollback(conn, bid, row)
        conn.execute("UPDATE inflight SET state=? WHERE id=?", (state, body.id))
        th.add_event(conn, bid, "半烫收口", f"{state}|{detail}")
        th.refresh_verify(conn, bid)
        return {"状态": state, "说明": detail, "现档": th.get_tier(conn, bid), "回退账": rollback}


@router.get("/烫核")
def get_verify():
    with db() as conn:
        bid = th.active_board_id(conn)
        th.refresh_verify(conn, bid)
        rows = conn.execute(
            "SELECT * FROM verify_proj WHERE board_id=? ORDER BY id", (bid,)
        ).fetchall()
        return {
            "板芯": bid,
            "投影": [row_dict(r) for r in rows],
            "档位": th.get_tier(conn, bid),
            "最高": th.max_probe_c(conn, bid),
            "预算": th.get_budget(conn, bid),
        }


@router.get("/急冷")
def get_force_cool():
    with db() as conn:
        bid = th.active_board_id(conn)
        row = conn.execute("SELECT * FROM cool_state WHERE board_id=?", (bid,)).fetchone()
        return {"板芯": bid, "急冷": row_dict(row)}


@router.post("/急冷")
def force_cool():
    with db() as conn:
        bid = th.active_board_id(conn)
        conn.execute(
            "UPDATE cool_state SET remain_sec=0, forced='是', fan='强风' WHERE board_id=?",
            (bid,),
        )
        conn.execute(
            "UPDATE probes SET celsius = MAX(20.0, celsius - 20.0), at=? WHERE board_id=? AND alive='是'",
            (now(), bid),
        )
        th.maybe_auto_tier(conn, bid)
        th.add_event(conn, bid, "急冷", "强风")
        th.refresh_verify(conn, bid)
        return {
            "最高": th.max_probe_c(conn, bid),
            "档位": th.get_tier(conn, bid),
            "冷却": row_dict(
                conn.execute("SELECT * FROM cool_state WHERE board_id=?", (bid,)).fetchone()
            ),
        }
