import React, { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import "../ledger.css";

const DOCTRINES = [
  { value: "skip", label: "听一步到最严", hint: "可全速直落停写/只读，中间降频可以没有，烫迹一条改档" },
  { value: "step", label: "听强制阶梯", hint: "必须逐档推进，降频停留要在烫迹/档位史核到" },
];

function Cell({ label, value, tone }) {
  return (
    <div className="cell">
      <div className="cell-label">{label}</div>
      <div className={`cell-value ${tone || ""}`}>{value ?? "-"}</div>
    </div>
  );
}

export default function Ledger() {
  const [book, setBook] = useState(null);
  const [five, setFive] = useState(null);
  const [audit, setAudit] = useState(null);
  const [fixtures, setFixtures] = useState(null);
  const [tickSec, setTickSec] = useState(8);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  const load = useCallback(async () => {
    try {
      const [b, f, a, fx] = await Promise.all([
        api("/跨档/账册"),
        api("/跨档/五格"),
        api("/跨档/验账"),
        api("/跨档/夹具"),
      ]);
      setBook(b);
      setFive(f);
      setAudit(a);
      setFixtures(fx);
      setErr("");
    } catch (e) {
      setErr(String(e.message || e));
    }
  }, []);

  useEffect(() => {
    load();
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [load]);

  const act = async (path, body, okMsg) => {
    setErr("");
    setMsg("");
    try {
      const r = await api(path, { method: "POST", body: JSON.stringify(body || {}) });
      setMsg(okMsg || "已执行");
      await load();
      return r;
    } catch (e) {
      setErr(String(e.message || e));
      return null;
    }
  };

  const doctrine = book?.听法 || five?.听法 || "skip";
  const stair = book?.在阶;
  const rounds = book?.账册 || [];
  const mao = five?.跨档卯 || {};
  const delta = five?.加压前后温差 || {};

  return (
    <div className="ledger-page">
      <h1>跨档账</h1>
      <p className="lead">
        一次加压跨两阈，档名路径只听一种：<b>一步到最严（skip）</b> 或 <b>强制阶梯（step）</b>。
        账册持久化在库，进程重开后五格仍可读；烫核投影只旁读最终档，序列以本账与档位史为准。
      </p>
      {err && <div className="err">{err}</div>}
      {msg && <div className="ok ledger-msg">{msg}</div>}

      <div className="card">
        <h2>升温跨档路径听谁（一次只听一种，按板芯持久化）</h2>
        <div className="row doctrine-row">
          {DOCTRINES.map((d) => (
            <button
              key={d.value}
              className={doctrine === d.value ? "primary" : ""}
              onClick={() => act("/跨档/听法", { 听法: d.value }, `已切到「${d.label}」`)}
              title={d.hint}
            >
              {d.label}
              <span className="doctrine-code">{d.value}</span>
            </button>
          ))}
          <button onClick={load}>刷新账册</button>
        </div>
        <div className="muted">当前听法：<b>{book?.听法名 || "-"}</b>（{doctrine}）。切换后下一轮加压按此账法落路径；同一袋内连续两轮不得翻听。</div>
      </div>

      <div className="card">
        <h2>最新一轮五格（进程重开后仍可读）</h2>
        <div className="cell-grid">
          <Cell label="① 升前档名" value={five?.升前档名} />
          <Cell label="② 中间降频有无" value={five?.中间降频有无} tone={five?.中间降频有无 === "有" ? "warn" : "ok"} />
          <Cell label="③ 最终档名" value={five?.最终档名} />
          <Cell
            label="④ 跨档卯成败"
            value={mao.成败 ? `${mao.成败} · ${mao.结果 || ""}` : "本拍无卯"}
            tone={mao.成败 === "败" ? "bad" : mao.成败 === "成" ? "ok" : ""}
          />
          <Cell
            label="⑤ 加压前后温差℃"
            value={delta.温差 != null ? `${delta.温前} → ${delta.温后}（Δ${delta.温差}）` : "-"}
          />
        </div>
        <div className="muted" style={{ marginTop: 8 }}>
          {five?.有账 ? (
            <>轮次 #{five.轮次id} · 袋「{five.袋}」{five.夹具 ? ` · 夹具 ${five.夹具}` : ""} · 状态 {five.状态} · 序列 {JSON.stringify(five.序列 || [])}</>
          ) : "尚无跨档轮次，去负载页做一次加压。"}
        </div>
      </div>

      <div className="card">
        <h2>阶梯定时器（仅强制阶梯听法的在途阶梯）</h2>
        {stair ? (
          <>
            <div className="cell-grid">
              <Cell label="当前阶梯档" value={stair.step_tier} tone="warn" />
              <Cell label="目标档" value={stair.target_tier} />
              <Cell label="状态" value={stair.status} />
              <Cell label="停留钟(s)" value={`${Number(stair.dwell_done).toFixed(0)} / ${stair.dwell_required}`} />
              <Cell label="已走序列" value={JSON.stringify(stair.steps || [])} />
            </div>
            <div className="row">
              <input type="number" value={tickSec} min={0} onChange={(e) => setTickSec(Number(e.target.value))} style={{ width: 90 }} />
              <button className="primary" onClick={() => act("/跨档/阶梯滴答", { seconds: tickSec }, "阶梯滴答已推进")}>阶梯滴答（推进停留钟）</button>
              <button onClick={() => act("/跨档/中止", { reason: "页面中止" }, "已中止阶梯并回退升前档")}>中止半截升档（同回升前档）</button>
            </div>
            <div className="muted">降频停留秒核够、且最高温仍支撑下一档阈时，才提交下一档并在档位史留下 dwell_sec 证据。</div>
          </>
        ) : (
          <div className="muted">当前没有在途阶梯。step 听法下一次加压跨两阈后，会先停在降频等待滴答推进。</div>
        )}
      </div>

      <div className="card">
        <h2>跨档轮次账（{rounds.length}）</h2>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>#</th><th>袋/夹具</th><th>账类</th><th>听法</th><th>升前→最终</th>
                <th>档名序列</th><th>中间降频</th><th>改档行</th><th>温差</th><th>卯</th><th>状态</th>
              </tr>
            </thead>
            <tbody>
              {rounds.map((r) => (
                <tr key={r.id}>
                  <td>{r.id}<div className="muted">{r.轮次序号}轮</div></td>
                  <td>{r.bag}{r.fixture ? <div className="muted">{r.fixture}</div> : null}</td>
                  <td><span className={`tag tag-${r.账类 === "人为松回" ? "gray" : r.账类 === "半截中止" ? "half" : "jump"}`}>{r.账类}</span></td>
                  <td>{r.doctrine === "step" ? "阶梯" : "一步"}</td>
                  <td>{r.升前档名} → <b>{r.最终档名}</b></td>
                  <td className="seq">{(r.序列list || []).join(" → ")}</td>
                  <td className={r.中间降频有无 === "有" ? "warn" : "muted"}>{r.中间降频有无}</td>
                  <td>{r.改档行数}</td>
                  <td>{r.温差}</td>
                  <td>{r.卯成败 ? <span className={r.卯成败 === "败" ? "bad" : "ok"}>{r.卯成败}</span> : <span className="muted">—</span>}</td>
                  <td>{r.状态}</td>
                </tr>
              ))}
              {!rounds.length && <tr><td colSpan={11} className="muted">暂无账行</td></tr>}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <h2>验账（红线与对称规则机器核对）</h2>
        {audit && (
          <>
            <div className={audit.账平 ? "ok" : "bad"} style={{ fontWeight: 700, marginBottom: 8 }}>
              {audit.账平 ? `账平：${audit.检查数} 项全部通过` : `有 ${audit.失败数}/${audit.检查数} 项不平`}
            </div>
            <div className="audit-list">
              {(audit.检查 || []).map((c, i) => (
                <div key={i} className={`audit-item ${c.通过 ? "ok" : "bad"}`}>
                  <span className="audit-mark">{c.通过 ? "✓" : "✗"}</span>
                  <span>{c.规则}</span>
                  {!c.通过 && <span className="muted audit-detail">{c.明细}</span>}
                </div>
              ))}
            </div>
          </>
        )}
      </div>

      <div className="card">
        <h2>题面夹具目录与长度对拍</h2>
        <div className="table-wrap">
          <table>
            <thead><tr><th>袋</th><th>夹具/载荷</th><th>走法与期望</th><th>长度</th></tr></thead>
            <tbody>
              {(fixtures?.夹具 || []).map((f, i) => (
                <tr key={i}>
                  <td>{f.袋}</td>
                  <td>{f.夹具 || f.载荷}</td>
                  <td>
                    <div>{f.走法 || ""}</div>
                    <div className="muted">{f["skip期望"] || f["step期望"] || f["期望"] || ""}</div>
                  </td>
                  <td>
                    {f["载荷UTF8字节长"] != null && <div>卯 {f["载荷UTF8字节长"]}B/{f["载荷字符长"]}字</div>}
                    {f["旁证串UTF8字节长"] != null && <div>旁证 {f["旁证串UTF8字节长"]}B/{f["旁证串字符长"]}字</div>}
                    {f["长度与单阈14甲旁证串不同"] === true && <div className="ok">长度不同 ✓</div>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
