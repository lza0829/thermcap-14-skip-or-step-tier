import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Load() {
  const [data, setData] = useState(null);
  const [delta, setDelta] = useState(26);
  const [last, setLast] = useState(null);
  const [err, setErr] = useState("");
  const load = () => api("/负载").then(setData).catch((e) => setErr(String(e.message || e)));
  useEffect(() => { load(); }, []);
  const run = async (path) => {
    setErr("");
    try {
      const r = await api(path, { method: "POST", body: JSON.stringify({ delta_c: Number(delta) }) });
      if (path.endsWith("/加压")) setLast(r);
      await load();
    } catch (e) {
      setErr(String(e.message || e));
    }
  };
  const cell = last?.跨档?.轮次账;
  return (
    <div>
      <h1>负载</h1>
      <p className="lead">加压抬温，卸压降温。一次加压即可把最高温打进停写温区；抬温后按当前听法推动档位，回执序列立刻可对。</p>
      {err && <div className="err">{err}</div>}
      <div className="row">
        <input type="number" value={delta} onChange={(e) => setDelta(e.target.value)} />
        <button className="primary" onClick={() => run("/负载/加压")}>加压</button>
        <button onClick={() => run("/负载/卸压")}>卸压</button>
        <button onClick={load}>刷新</button>
      </div>
      {last && (
        <div className="card" style={{ marginTop: 12 }}>
          <h2>本次加压对拍</h2>
          <div className="grid">
            <div><div className="muted">加压前最高 → 后</div><div className="metric" style={{ fontSize: 20 }}>{last.加压前最高} → {last.最高}℃</div></div>
            <div><div className="muted">升后档位</div><div className="metric" style={{ fontSize: 20 }}>{last.档位}</div></div>
            <div><div className="muted">听法</div><div className="metric" style={{ fontSize: 20 }}>{last.跨档?.听法名 || "-"}</div></div>
            <div><div className="muted">档名序列 / 改档行</div><div className="metric" style={{ fontSize: 18 }}>{cell ? (cell.序列 || []).join(" → ") : "-"}<span className="muted">（{cell?.改档行数 ?? 0} 行）</span></div></div>
          </div>
          {last.跨档?.stair && (
            <div className="muted" style={{ marginTop: 8 }}>
              阶梯未走完：当前停在 <b>{last.跨档.stair.step_tier}</b>，到「跨档账」页推进阶梯滴答。
            </div>
          )}
          <div className="muted" style={{ marginTop: 6 }}>
            越过阈：{((cell?.阈拓印?.越过阈) || []).map((x) => `${x.阈}(${x.值})`).join("、") || "无"}；
            落点温区：{cell?.阈拓印?.落点温区 || "-"}
          </div>
        </div>
      )}
      <div className="card">
        <h2>加压记录</h2>
        <table>
          <thead><tr><th>动作</th><th>Δ℃</th><th>结果</th><th>时间</th></tr></thead>
          <tbody>
            {(data?.记录 || []).map((r) => (
              <tr key={r.id}><td>{r.action}</td><td>{r.delta_c}</td><td>{r.result}</td><td>{r.at}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
