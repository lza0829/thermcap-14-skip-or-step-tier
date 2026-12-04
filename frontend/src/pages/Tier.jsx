import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";

const TIERS = ["全速", "降频", "只读", "停写"];
const CHANGE_LABEL = {
  升温跳档: "升温跳档",
  阶梯升档: "阶梯升档",
  冷却恢复: "冷却恢复",
  手动改档: "手动改档",
  人为松回: "人为松回·灰签",
  半截回退: "半截回退",
  种子: "种子",
};

export default function Tier() {
  const [tier, setTier] = useState("");
  const [doctrine, setDoctrine] = useState("");
  const [history, setHistory] = useState([]);
  const [err, setErr] = useState("");
  const [notice, setNotice] = useState("");
  const load = async () => {
    try {
      const d = await api("/档位");
      setTier(d.档位);
      setDoctrine(d.听法 || "");
      const h = await api("/档位/史?limit=50");
      setHistory(h.档位史 || []);
      setErr("");
    } catch (e) {
      setErr(String(e.message || e));
    }
  };
  useEffect(() => { load(); }, []);
  const setManual = async (t) => {
    setErr("");
    setNotice("");
    try {
      const r = await api("/档位/手动", { method: "POST", body: JSON.stringify({ tier: t }) });
      setNotice(r.松回 ? `已${r.灰签 || "松回"}：${t}` : `已手动改到 ${t}`);
      await load();
    } catch (e) {
      setErr(String(e.message || e));
    }
  };
  return (
    <div>
      <h1>档位</h1>
      <p className="lead">全速、降频、只读、停写。升温跨档听「跨档账」里选定的听法；手动进停写必须已达停写阈，从停写松回记灰签。</p>
      {err && <div className="err">{err}</div>}
      {notice && <div className="ok" style={{ margin: "8px 0" }}>{notice}</div>}
      <div className="grid">
        <div className="card">
          <h2>当前档位</h2>
          <div className="metric">{tier || "-"}</div>
        </div>
        <div className="card">
          <h2>当前听法</h2>
          <div className="metric" style={{ fontSize: 20 }}>
            {doctrine === "step" ? "强制阶梯（step）" : doctrine === "skip" ? "一步到最严（skip）" : "-"}
          </div>
          <div className="muted">到「跨档账」页可切换，切换持久化、重开不丢。</div>
        </div>
      </div>
      <div className="row">
        {TIERS.map((t) => (
          <button key={t} className={t === tier ? "primary" : ""} onClick={() => setManual(t)}>{t}</button>
        ))}
        <button onClick={load}>刷新</button>
        <Link className="btn" to="/ledger">去跨档账看序列</Link>
      </div>
      <div className="card">
        <h2>档位史（每次档名变更都落痕，阶梯中间降频可在此核到）</h2>
        <div className="table-wrap">
          <table>
            <thead><tr><th>时间</th><th>从</th><th>到</th><th>类型</th><th>袋</th><th>停留秒</th><th>依据</th></tr></thead>
            <tbody>
              {history.map((r) => (
                <tr key={r.id}>
                  <td>{r.at}</td>
                  <td>{r.from_tier}</td>
                  <td><b>{r.tier}</b></td>
                  <td><span className={`tag-mini ${r.change_type === "人为松回" ? "gray" : r.change_type === "半截回退" ? "half" : ""}`}>{CHANGE_LABEL[r.change_type] || r.change_type}</span></td>
                  <td>{r.bag || <span className="muted">—</span>}</td>
                  <td>{r.dwell_sec ? Number(r.dwell_sec).toFixed(0) : ""}</td>
                  <td className="muted">{r.reason}</td>
                </tr>
              ))}
              {!history.length && <tr><td colSpan={7} className="muted">暂无档位史</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
