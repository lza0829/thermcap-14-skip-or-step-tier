#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
thermcap-14「skip-or-step-tier」跨两阈升温账 —— 对称核验脚本（零第三方依赖客户端）。

覆盖题面走法与红线：
  A 侧 听一步到最严(skip)：一次加压跨两阈直落停写、唯一改档行、卯回执跟序列；
    连续两轮不翻听；单阈14甲另袋只过升档阈；松回14甲灰签不入跳档袋；
    未达停写阈人工进停写被拒；副芯不被连坐、副芯壳温差记〇；进程重启五格可读。
  B 侧 听强制阶梯(step)：跨两阈后先落降频并掐在停留，阶梯滴答核到降频停留后
    逐档 [全速,降频,只读,停写]；卯回执跟最终序列；连续两轮不翻听；
    半14 半截升档失败经半烫收口回退、档名同回全速且降频仍可核；
    单阈14甲 step 下只落降频；重启后五格仍可读；/跨档/验账 账平。

用法：
  python3 scripts/verify_cross_tier.py
  VERIFY_PYTHON=/path/to/venv/bin/python python3 scripts/verify_cross_tier.py
  python3 scripts/verify_cross_tier.py --base-url http://127.0.0.1:12800   # 对已在跑的服务只做HTTP核验
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
VENV_PY = Path("/tmp/thermcap-venv/bin/python")
SERVER_PY = os.environ.get("VERIFY_PYTHON") or (
    str(VENV_PY) if VENV_PY.exists() else sys.executable
)

MAO_PAYLOAD = "卯跨两阈主袋14"          # 6 汉字 + 14 = 20 UTF-8 字节
SINGLE_STR = "单阈14甲旁证"              # 5 汉字 + 14 = 17 UTF-8 字节（长度必须不同于卯载荷）

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    CHECKS.append((name, bool(ok), detail))
    mark = "PASS" if ok else "FAIL"
    print(f"  [{mark}] {name}" + (f" —— {detail}" if detail and not ok else (f"（{detail}）" if detail else "")))
    return bool(ok)


class Client:
    def __init__(self, base: str):
        self.base = base.rstrip("/")

    def call(self, path: str, method: str = "GET", body=None, timeout: float = 30):
        url = self.base + "/api" + urllib.parse.quote(path, safe="/?=&%")
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                text = r.read().decode("utf-8")
                return r.status, (json.loads(text) if text else None)
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            try:
                return e.code, json.loads(text)
            except Exception:
                return e.code, {"raw": text}

    def get(self, path: str):
        return self.call(path)[1]

    def post(self, path: str, body=None):
        return self.call(path, "POST", {} if body is None else body)

    def expect_ok(self, name: str, method_path: str, body=None):
        st, d = self.post(method_path, body) if method_path.endswith(("加压", "滴答", "听法", "收口", "开始", "中止")) else self.call(method_path, "POST", body or {})
        return st, d


class Server:
    def __init__(self, port: int, db_dir: Path):
        self.port = port
        self.db_path = db_dir / f"thermcap-{port}.db"
        self.log_path = db_dir / f"server-{port}.log"
        self.proc: subprocess.Popen | None = None
        self.log_f = None

    def start(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["THERMCAP_DB"] = str(self.db_path)
        self.log_f = open(self.log_path, "w", encoding="utf-8")
        self.proc = subprocess.Popen(
            [SERVER_PY, "-m", "uvicorn", "app.main:app",
             "--host", "127.0.0.1", "--port", str(self.port)],
            cwd=str(BACKEND), env=env, stdout=self.log_f, stderr=subprocess.STDOUT,
        )
        c = Client(f"http://127.0.0.1:{self.port}")
        deadline = time.time() + 60
        while time.time() < deadline:
            if self.proc.poll() is not None:
                self.log_f.flush()
                raise RuntimeError(f"服务器启动失败，日志见 {self.log_path}\n{self.log_path.read_text(errors='replace')[-2000:]}")
            try:
                st, _ = c.call("/健康")
                if st == 200:
                    return c
            except Exception:
                pass
            time.sleep(0.5)
        raise TimeoutError(f"服务器健康检查超时，日志 {self.log_path}")

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=12)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=10)
        if self.log_f:
            self.log_f.close()

    def restart(self) -> Client:
        self.stop()
        time.sleep(1.0)
        return self.start()


# ---------------------------------------------------------------- 场景辅助

def max_temp(c: Client, board_id=None) -> float:
    p = "/探温" + (f"?board_id={board_id}" if board_id else "")
    return float(c.get(p)["最高"])


def tier_of(c: Client, board_id=None) -> str:
    p = "/档位" + (f"?board_id={board_id}" if board_id else "")
    return c.get(p)["档位"]


def recover_full(c: Client):
    """急冷+卸压把温度压到降档阈以下并等冷却钟走完，使主芯回到全速。"""
    for _ in range(8):
        c.post("/急冷", {})
        if tier_of(c) == "全速" and max_temp(c) <= 45.0:
            return
        c.post("/负载/卸压", {"delta_c": 30})
        if tier_of(c) == "全速" and max_temp(c) <= 45.0:
            return
        c.post("/冷却/滴答", {"seconds": 20})
    raise RuntimeError(f"恢复全速失败：tier={tier_of(c)} max={max_temp(c)}")


def pressure_to(c: Client, bag: str, target: float, fixture: str = "") -> dict:
    before = max_temp(c)
    delta = round(target - before, 1)
    st, d = c.post("/负载/加压", {"delta_c": delta, "bag": bag, "fixture": fixture})
    assert st == 200, f"加压失败 {st} {d}"
    return d


def five(c: Client, **kw) -> dict:
    q = urllib.parse.urlencode({k: v for k, v in kw.items() if v is not None})
    return c.get("/跨档/五格" + (f"?{q}" if q else ""))


def run_phase_a(c: Client, tag: str):
    print(f"\n========== A 侧：听一步到最严（skip） {tag} ==========")
    rules = c.get("/温规")["温规"]
    check("旁读温规三阈", float(rules["up_celsius"]) == 70.0
          and float(rules["read_only_celsius"]) == 75.0
          and float(rules["stop_write_celsius"]) == 85.0,
          f"up={rules['up_celsius']} ro={rules.get('read_only_celsius')} sw={rules.get('stop_write_celsius')}")
    check("加压前档位页仍是全速", tier_of(c) == "全速", f"档位={tier_of(c)}")
    check("加压前最高温在升档阈下", max_temp(c) < 70.0, f"最高={max_temp(c)}")
    check("副芯初始档名全速、壳温41", tier_of(c, 2) == "全速"
          and abs(max_temp(c, 2) - 41.0) < 0.01, f"副芯档={tier_of(c,2)} 最高={max_temp(c,2)}")

    st, d = c.post("/跨档/听法", {"听法": "一步到最严"})
    check("切换听法=skip(中文名归一)", st == 200 and d["听法"] == "skip", json.dumps(d, ensure_ascii=False))

    # ---- 主袋第一轮：一次加压跨两阈打进停写区 ----
    r1 = pressure_to(c, "主袋", 89.0, "跨两阈主袋")
    cross1 = r1["跨档"]
    rid1 = cross1["round_id"]
    cell1 = cross1["轮次账"]
    check("一次加压后最高打进停写温区", r1["最高"] >= 85.0, f"最高={r1['最高']}")
    check("升后档位=停写", r1["档位"] == "停写" and tier_of(c) == "停写", f"档位={r1['档位']}")
    check("skip序列只有[全速,停写]", cell1["序列"] == ["全速", "停写"], str(cell1["序列"]))
    check("skip中间降频有无=无", cell1["中间降频有无"] == "无", cell1["中间降频有无"])
    check("skip烫迹改档行条数=1", cell1["改档行数"] == 1, f"改档行数={cell1['改档行数']}")
    expl = cell1["阈拓印"]
    crossed = [x["阈"] for x in expl["越过阈"]]
    check("拓印解释跨过升档阈与只读阈(并入停写)", "升档阈" in crossed and "只读阈" in crossed
          and expl["落点温区"] == "停写", f"越过={crossed} 落点={expl['落点温区']}")
    check("加压前后温差落账", abs(cell1["加压前后温差"]["温差"] - 25.5) < 0.15,
          json.dumps(cell1["加压前后温差"], ensure_ascii=False))
    check("主袋轮副芯壳温差记〇", abs(cell1["副芯壳温差"]) < 1e-9, f"副芯壳温差={cell1['副芯壳温差']}")
    hist = c.get("/档位/史?limit=20")["档位史"]
    h1 = [h for h in hist if h.get("round_id") == rid1]
    check("档位史可核唯一改档(全速→停写)", len(h1) == 1 and h1[0]["from_tier"] == "全速"
          and h1[0]["tier"] == "停写" and h1[0]["change_type"] == "升温跳档",
          json.dumps(h1, ensure_ascii=False))
    trail = c.get("/烫迹")["事件"]
    jump_rows = [e for e in trail if e["kind"] == "改档" and f"账{rid1}" in e["detail"]]
    check("烫迹改档行与账一致", len(jump_rows) == 1 and jump_rows[0]["detail"].startswith("停写|"),
          json.dumps(jump_rows, ensure_ascii=False)[:200])
    check("副芯档名未被带走", tier_of(c, 2) == "全速" and max_temp(c, 2) == 41.0, "")

    # ---- 升档后再许写跨档卯：回执须跟序列（终档停写 → 拒写，tier_seen=停写）----
    st, w = c.post("/许写", {"payload": MAO_PAYLOAD, "round_id": rid1})
    check("卯许写HTTP200(业务失败也是回执)", st == 200 and w["结果"].startswith("失败:停写档"), w.get("结果", ""))
    check("卯回执所见档跟序列终档", w["档位"] == "停写" and w["账"] is not None
          and w["账"]["跨档卯"]["成败"] == "败", json.dumps(w.get("账", {}).get("跨档卯"), ensure_ascii=False))
    receipts = c.get("/许写")["回执"]
    r0 = receipts[0]
    check("write_log卯载荷/tier_seen落痕", r0["payload"] == MAO_PAYLOAD and r0["tier_seen"] == "停写",
          f"{r0['payload']}@{r0['tier_seen']}={r0['result']}")
    cat = c.get("/跨档/夹具")["夹具"]
    mao_cat = next(x for x in cat if x["袋"] == "跨档卯")
    ctrl_cat = next(x for x in cat if x["袋"] == "单阈14甲")
    check("卯字载荷长度≠单阈14甲旁证串",
          mao_cat["载荷UTF8字节长"] != ctrl_cat["旁证串UTF8字节长"]
          and len(MAO_PAYLOAD.encode()) != len(SINGLE_STR.encode()),
          f"卯{len(MAO_PAYLOAD.encode())}B vs 旁证{len(SINGLE_STR.encode())}B")

    # ---- 连续跨阈第二轮：同一听法不得翻听 ----
    recover_full(c)
    check("第二轮前回到全速", tier_of(c) == "全速", f"tier={tier_of(c)} max={max_temp(c)}")
    r2 = pressure_to(c, "主袋", 89.0, "跨两阈主袋第二轮")
    rid2 = r2["跨档"]["round_id"]
    cell2 = r2["跨档"]["轮次账"]
    check("第二轮仍skip直落停写", cell2["听法"] == "skip" and cell2["序列"] == ["全速", "停写"],
          f"听法={cell2['听法']} 序列={cell2['序列']}")
    book = c.get("/跨档/账册?bag=主袋")
    main_rounds = [r for r in book["账册"] if r["bag"] == "主袋"]
    check("主袋两轮听法一致不翻听", len(main_rounds) >= 2 and {r["doctrine"] for r in main_rounds} == {"skip"},
          str([(r["id"], r["doctrine"]) for r in main_rounds]))

    # ---- 单阈14甲：另袋，只过升档阈 ----
    recover_full(c)
    rc = pressure_to(c, "单阈14甲", 72.0, "14甲")
    ccell = rc["跨档"]["轮次账"]
    ridc = ccell["轮次id"]
    check("单阈14甲只落降频(不过只读/停写)", rc["档位"] == "降频" and ccell["最终档名"] == "降频"
          and ccell["序列"] == ["全速", "降频"], f"档位={rc['档位']} 序列={ccell['序列']}")
    crossed_c = [x["阈"] for x in ccell["阈拓印"]["越过阈"]]
    check("单阈14甲拓印仅越升档阈", crossed_c == ["升档阈"], str(crossed_c))
    st, wc = c.post("/许写", {"payload": SINGLE_STR, "bag": "单阈14甲"})
    check("单阈14甲旁证串在降频档可写(对照成立)", st == 200 and wc["结果"] == "成功" and wc["档位"] == "降频",
          f"{wc.get('结果')}@{wc.get('档位')}")

    # ---- 松回14甲：先合法打进停写，再人为松回，灰签不得进跳档袋 ----
    recover_full(c)
    rs = pressure_to(c, "主袋", 89.0, "松回14甲起档")  # 合法停写建立（计入主袋）
    check("松回前置：已合法到达停写温区", rs["档位"] == "停写" and rs["最高"] >= 85, f"max={rs['最高']}")
    st, mr = c.post("/档位/手动", {"tier": "只读", "bag": "松回14甲", "reason": "人为松回"})
    check("从停写人为松回只读成功", st == 200 and mr["档位"] == "只读" and mr["松回"] is True
          and mr["灰签"] == "灰签", json.dumps(mr, ensure_ascii=False)[:200])
    rel = five(c, bag="松回14甲")
    check("松回14甲账=人为松回[停写,只读]", rel["账类"] == "人为松回" and rel["升前档名"] == "停写"
          and rel["最终档名"] == "只读" and rel["序列"] == ["停写", "只读"],
          json.dumps({k: rel.get(k) for k in ("账类", "升前档名", "最终档名", "序列")}, ensure_ascii=False))
    trail = c.get("/烫迹")["事件"]
    gray = [e for e in trail if e["kind"] == "松回" and "灰签" in e["detail"] and "松回14甲" in e["detail"]]
    check("烫迹有灰签松回行", len(gray) >= 1, json.dumps(gray[:1], ensure_ascii=False)[:200])
    rel_book = c.get("/跨档/账册?bag=松回14甲")["账册"]
    check("松回袋内无升温跳档账", all(r["账类"] == "人为松回" for r in rel_book) and len(rel_book) == 1,
          str([(r["id"], r["账类"]) for r in rel_book]))

    # ---- 红线：冷却到低温后，未达停写阈人工进停写必须先红 ----
    recover_full(c)
    st, bad = c.post("/档位/手动", {"tier": "停写"})
    check("未达停写阈人工进停写被拒(400)", st == 400 and "停写阈" in (bad.get("detail") or ""),
          f"st={st} detail={bad.get('detail')}")
    check("被拒后档名仍是全速", tier_of(c) == "全速", f"tier={tier_of(c)}")

    # ---- 验账机器：A 侧全平 ----
    audit = c.get("/跨档/验账")
    failed = [x for x in audit["检查"] if not x["通过"]]
    check("A侧 /跨档/验账 账平", audit["账平"], "失败项: " + "; ".join(f"{x['规则']}({x['明细'][:80]})" for x in failed[:8]))

    return {"rid1": rid1, "ridc": ridc, "rel_id": rel["轮次id"], "rid2": rid2}


def run_phase_b(c: Client, tag: str):
    print(f"\n========== B 侧：听强制阶梯（step） {tag} ==========")
    st, d = c.post("/跨档/听法", {"听法": "强制阶梯"})
    check("切换听法=step(中文名归一)", st == 200 and d["听法"] == "step", json.dumps(d, ensure_ascii=False))

    # ---- 主袋 step：一次加压跨两阈 → 立刻只到降频并掐在停留 ----
    r1 = pressure_to(c, "主袋", 89.0, "跨两阈主袋-step")
    cross1 = r1["跨档"]
    rid1 = cross1["round_id"]
    cell1 = cross1["轮次账"]
    check("step加压后先落降频(不直跳停写)", r1["档位"] == "降频" and cell1["最终档名"] == "降频"
          and cell1["序列"] == ["全速", "降频"], f"档位={r1['档位']} 序列={cell1['序列']}")
    check("step中间降频有无=有", cell1["中间降频有无"] == "有", cell1["中间降频有无"])
    stair = cross1["stair"]
    check("阶梯状态机挂起在降频停留", stair is not None and stair["step_tier"] == "降频"
          and stair["status"] == "停留中" and stair["dwell_required"] == 8.0,
          json.dumps(stair, ensure_ascii=False)[:200])
    hist = c.get("/档位/史?limit=20")["档位史"]
    h1 = [h for h in hist if h.get("round_id") == rid1]
    check("档位史已核到降频档名", len(h1) == 1 and h1[0]["tier"] == "降频"
          and h1[0]["change_type"] == "阶梯升档", json.dumps(h1, ensure_ascii=False))

    # 停留未够：滴答4s 不推进
    st, t4 = c.post("/跨档/阶梯滴答", {"seconds": 4})
    check("降频停留未满不进档", st == 200 and t4["推进"] is False and t4["档位"] == "降频"
          and abs(t4["停留剩余"] - 4.0) < 0.1, json.dumps(t4, ensure_ascii=False)[:200])
    # 再滴答8s（累计12s ≥ 8s）：核到降频停留后进入只读
    st, t8 = c.post("/跨档/阶梯滴答", {"seconds": 8})
    check("降频停留核够后推进只读", t8["推进"] is True and t8["档位"] == "只读",
          json.dumps(t8, ensure_ascii=False)[:200])
    hist = c.get("/档位/史?limit=20")["档位史"]
    hdown = [h for h in hist if h.get("round_id") == rid1 and h["from_tier"] == "降频"]
    check("降频停留秒在档位史有据", len(hdown) == 1 and float(hdown[0]["dwell_sec"]) >= 8.0,
          json.dumps([(h["from_tier"], h["tier"], h["dwell_sec"]) for h in hdown], ensure_ascii=False))
    # 再一个停留周期：只读 → 停写，阶梯完成
    st, t9 = c.post("/跨档/阶梯滴答", {"seconds": 8})
    check("阶梯走完到停写", t9["推进"] is True and t9.get("完成") is True and t9["档位"] == "停写"
          and t9["序列"] == ["全速", "降频", "只读", "停写"], json.dumps(t9, ensure_ascii=False)[:220])
    cell1b = five(c, round_id=rid1)
    check("step主袋序列完整/改档3行/中间降频有", cell1b["序列"] == ["全速", "降频", "只读", "停写"]
          and cell1b["改档行数"] == 3 and cell1b["中间降频有无"] == "有" and cell1b["最终档名"] == "停写",
          json.dumps({k: cell1b.get(k) for k in ("序列", "改档行数", "中间降频有无", "最终档名")}, ensure_ascii=False))

    # ---- 升档后许写跨档卯：回执跟最终序列（停写拒写，所见档=停写）----
    st, w = c.post("/许写", {"payload": MAO_PAYLOAD, "round_id": rid1})
    check("step卯回执=停写档失败且跟序列", w["结果"].startswith("失败:停写档") and w["档位"] == "停写"
          and w["账"]["跨档卯"]["成败"] == "败", w.get("结果", ""))

    # ---- 连续跨阈第二轮：step 不得翻听 ----
    recover_full(c)
    r2 = pressure_to(c, "主袋", 89.0, "主袋第二轮-step")
    rid2 = r2["跨档"]["round_id"]
    c.post("/跨档/阶梯滴答", {"seconds": 8})
    c.post("/跨档/阶梯滴答", {"seconds": 8})
    cell2 = five(c, round_id=rid2)
    check("第二轮step同样走完整阶梯", cell2["听法"] == "step"
          and cell2["序列"] == ["全速", "降频", "只读", "停写"], f"序列={cell2['序列']}")
    book = c.get("/跨档/账册?bag=主袋")
    main_rounds = [r for r in book["账册"] if r["bag"] == "主袋"]
    check("step主袋两轮听法一致不翻听", {r["doctrine"] for r in main_rounds} == {"step"}
          and len(main_rounds) == 2, str([(r["id"], r["doctrine"]) for r in main_rounds]))

    # ---- 半14：半截水位跨档掐在升档未完成；半烫失败收口 → 同回全速 ----
    recover_full(c)
    rh = pressure_to(c, "半14", 89.0, "半14")
    ridh = rh["跨档"]["round_id"]
    check("半14掐在升档未完成(降频停留中)", rh["档位"] == "降频"
          and rh["跨档"]["stair"] is not None and rh["跨档"]["stair"]["status"] == "停留中",
          f"档位={rh['档位']}")
    st, infl = c.post("/半烫/开始", {"payload": "半14半截升档", "bag": "半14"})
    iid = infl["id"]
    check("半烫在途建立并挂钩阶梯轮", st == 200 and infl["state"] == "在途" and infl.get("round_id") == ridh,
          json.dumps(infl, ensure_ascii=False)[:200])
    st, fin = c.post("/半烫/收口", {"id": iid, "success": False})
    check("半烫主动失败收口", st == 200 and fin["状态"] == "回退" and fin.get("回退账") is not None
          and fin["回退账"]["回退到"] == "全速", json.dumps(fin, ensure_ascii=False)[:220])
    check("半截失败后档名同回全速", tier_of(c) == "全速", f"tier={tier_of(c)}")
    hcell = five(c, round_id=ridh)
    check("半14账=半截中止/最终全速/序列含降频可核", hcell["状态"] == "半截中止"
          and hcell["最终档名"] == "全速" and hcell["升前档名"] == "全速"
          and hcell["序列"] == ["全速", "降频", "全速"] and hcell["中间降频有无"] == "有",
          json.dumps({k: hcell.get(k) for k in ("状态", "升前档名", "最终档名", "序列", "中间降频有无")}, ensure_ascii=False))
    hist = c.get("/档位/史?limit=30")["档位史"]
    hh = [h for h in hist if h.get("round_id") == ridh]
    check("半14档位史同时有降频与半截回退行",
          any(h["tier"] == "降频" for h in hh)
          and any(h["change_type"] == "半截回退" and h["tier"] == "全速" for h in hh),
          json.dumps([(h["from_tier"], h["tier"], h["change_type"]) for h in hh], ensure_ascii=False))

    # ---- step 下的单阈14甲对照：只过升档阈，只落降频、不挂阶梯 ----
    recover_full(c)
    rc = pressure_to(c, "单阈14甲", 72.0, "14甲-step")
    ccell = rc["跨档"]["轮次账"]
    check("step单阈14甲只落降频且无在阶", rc["档位"] == "降频" and rc["跨档"]["stair"] is None
          and [x["阈"] for x in ccell["阈拓印"]["越过阈"]] == ["升档阈"],
          f"档位={rc['档位']} stair={rc['跨档']['stair']}")

    check("B侧副芯仍不被连坐", tier_of(c, 2) == "全速" and max_temp(c, 2) == 41.0, "")
    audit = c.get("/跨档/验账")
    failed = [x for x in audit["检查"] if not x["通过"]]
    check("B侧 /跨档/验账 账平", audit["账平"], "失败项: " + "; ".join(f"{x['规则']}({x['明细'][:80]})" for x in failed[:10]))

    return {"rid1": rid1, "ridh": ridh, "ridc": ccell["轮次id"]}


def run_restart_check(server: Server, c: Client, ids: dict, label: str):
    print(f"\n========== 进程重开五格可读性（{label}） ==========")
    before = {}
    for key, rid in ids.items():
        cell = five(c, round_id=rid)
        before[key] = cell
    c2 = server.restart()
    check("重启后健康", c2.call("/健康")[0] == 200)
    for key, rid in ids.items():
        after = five(c2, round_id=rid)
        b = before[key]
        same = (
            after.get("升前档名") == b.get("升前档名")
            and after.get("中间降频有无") == b.get("中间降频有无")
            and after.get("最终档名") == b.get("最终档名")
            and after.get("跨档卯", {}).get("成败") == b.get("跨档卯", {}).get("成败")
            and abs(after.get("加压前后温差", {}).get("温差", 0) - b.get("加压前后温差", {}).get("温差", 0)) < 1e-6
            and after.get("听法") == b.get("听法")
            and after.get("序列") == b.get("序列")
        )
        check(f"重启后五格仍可读[{key}]", same,
              f"前={b.get('升前档名')}/{b.get('中间降频有无')}/{b.get('最终档名')}/卯{b.get('跨档卯',{}).get('成败')}/Δ{b.get('加压前后温差',{}).get('温差')} "
              f"后={after.get('升前档名')}/{after.get('中间降频有无')}/{after.get('最终档名')}/卯{after.get('跨档卯',{}).get('成败')}/Δ{after.get('加压前后温差',{}).get('温差')}")
    audit = c2.get("/跨档/验账")
    check("重启后验账仍账平", audit["账平"], f"失败{audit['失败数']}项")
    return c2


def static_ui_checks():
    print("\n========== 前端对拍/页面就位静态检查 ==========")
    load_src = (FRONTEND / "src/pages/Load.jsx").read_text(encoding="utf-8")
    check("负载页加压钮对接 /负载/加压", '"/负载/加压"' in load_src and "加压" in load_src, "")
    probe_src = (FRONTEND / "src/pages/Probe.jsx").read_text(encoding="utf-8")
    check("探温页读 /探温 最高温", '"/探温"' in probe_src and "最高" in probe_src, "")
    tier_src = (FRONTEND / "src/pages/Tier.jsx").read_text(encoding="utf-8")
    check("档位页保留四档与手动改档", all(t in tier_src for t in ("全速", "降频", "只读", "停写")), "")
    ledger_file = FRONTEND / "src/pages/Ledger.jsx"
    check("跨档账页存在", ledger_file.exists(), str(ledger_file))
    app_src = (FRONTEND / "src/App.jsx").read_text(encoding="utf-8")
    check("App 导航挂载跨档账页", "Ledger" in app_src and "/ledger" in app_src and "跨档账" in app_src, "")
    rules_src = (FRONTEND / "src/pages/Rules.jsx").read_text(encoding="utf-8")
    check("温规页旁读显式双阈字段", "read_only_celsius" in rules_src and "stop_write_celsius" in rules_src, "")


def main():
    base_url = None
    if "--base-url" in sys.argv:
        base_url = sys.argv[sys.argv.index("--base-url") + 1]

    static_ui_checks()

    if base_url:
        c = Client(base_url)
        print(f"\n========== 对已运行服务做HTTP核验：{base_url} ==========")
        # 简化：在给定服务上顺序跑 A/B（要求库为干净或可复用；脚本不负责清库）
        ids_a = run_phase_a(c, "external")
        ids_b = run_phase_b(c, "external")
    else:
        db_dir = Path(tempfile.mkdtemp(prefix="thermcap14-verify-"))
        print(f"临时核验库目录：{db_dir}")
        server_a = Server(12821, db_dir)
        c_a = server_a.start()
        try:
            ids_a = run_phase_a(c_a, "local")
            c_a2 = run_restart_check(server_a, c_a, {
                "A主袋卯轮": ids_a["rid1"],
                "A单阈14甲": ids_a["ridc"],
                "A松回14甲": ids_a["rel_id"],
            }, "skip 库")
        finally:
            server_a.stop()

        server_b = Server(12822, db_dir)
        c_b = server_b.start()
        try:
            ids_b = run_phase_b(c_b, "local")
            c_b2 = run_restart_check(server_b, c_b, {
                "B主袋阶梯卯轮": ids_b["rid1"],
                "B半14": ids_b["ridh"],
                "B单阈14甲": ids_b["ridc"],
            }, "step 库")
        finally:
            server_b.stop()
        shutil.rmtree(db_dir, ignore_errors=True)

    total = len(CHECKS)
    failed = [x for x in CHECKS if not x[1]]
    print(f"\n================ 核验汇总：{total - len(failed)}/{total} 通过，失败 {len(failed)} ================")
    if failed:
        for name, _, detail in failed:
            print(f"  FAIL: {name} —— {detail[:160]}")
        sys.exit(1)
    print("账平：两听法对称、夹具分袋、重启五格可读，全部对得上。")
    sys.exit(0)


if __name__ == "__main__":
    main()
