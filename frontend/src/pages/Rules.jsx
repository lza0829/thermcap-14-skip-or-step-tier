import React, { useEffect, useState } from "react";
import { api } from "../api";

const FIELDS = [
  ["up_celsius", "升档阈℃（降频入口）"],
  ["read_only_celsius", "只读阈℃"],
  ["stop_write_celsius", "停写阈℃"],
  ["down_celsius", "降档恢复阈℃"],
  ["cool_seconds", "冷却秒"],
  ["write_cost", "写扣点"],
];

export default function Rules() {
  const [rules, setRules] = useState(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const load = () => api("/温规").then((d) => setRules(d.温规)).catch((e) => setErr(String(e.message || e)));
  useEffect(() => { load(); }, []);
  const save = async () => {
    setErr("");
    setMsg("");
    try {
      const body = {
        up_celsius: Number(rules.up_celsius),
        down_celsius: Number(rules.down_celsius),
        cool_seconds: Number(rules.cool_seconds),
        write_cost: Number(rules.write_cost),
        frozen: rules.frozen,
        read_only_celsius: Number(rules.read_only_celsius),
        stop_write_celsius: Number(rules.stop_write_celsius),
      };
      const d = await api("/温规", { method: "POST", body: JSON.stringify(body) });
      setRules(d.温规);
      setMsg("温规已保存");
    } catch (e) {
      setErr(String(e.message || e));
    }
  };
  if (!rules) return <div><h1>温规</h1>{err && <div className="err">{err}</div>}</div>;
  return (
    <div>
      <h1>温规</h1>
      <p className="lead">升档阈、只读阈、停写阈、降档恢复阈、冷却秒、单次写扣点。核验拍中数字只许旁读，不得在跨阈中途改阈冒充跳档；冻结后拒改阈值。</p>
      {err && <div className="err">{err}</div>}
      {msg && <div className="ok" style={{ margin: "8px 0" }}>{msg}</div>}
      <div className="grid">
        {FIELDS.map(([k, label]) => (
          <div className="card" key={k}>
            <h2>{label}</h2>
            <input value={rules[k] ?? ""} onChange={(e) => setRules({ ...rules, [k]: e.target.value })} />
          </div>
        ))}
        <div className="card">
          <h2>冻结</h2>
          <select value={rules.frozen} onChange={(e) => setRules({ ...rules, frozen: e.target.value })}>
            <option value="否">否</option>
            <option value="是">是</option>
          </select>
        </div>
      </div>
      <div className="row">
        <button className="primary" onClick={save}>保存温规</button>
        <button onClick={load}>刷新</button>
      </div>
      <div className="muted" style={{ marginTop: 8 }}>
        阈值序约束：降档恢复阈 &lt; 升档阈 &lt; 只读阈 &lt; 停写阈（默认 45 &lt; 70 &lt; 75 &lt; 85）。
      </div>
    </div>
  );
}
