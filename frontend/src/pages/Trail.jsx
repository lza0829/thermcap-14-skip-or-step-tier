import React, { useEffect, useState } from "react";
import { api } from "../api";

const KIND_CLASS = {
  改档: "tag-mini",
  松回: "tag-mini gray",
  灰签: "tag-mini gray",
  阶梯停留: "tag-mini half",
  阶梯滴答: "tag-mini half",
  阶梯完成: "tag-mini",
  阶梯暂停: "tag-mini half",
  半截回退: "tag-mini half",
  听法: "tag-mini",
};

export default function Trail() {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const load = () => api("/烫迹").then(setData).catch((e) => setErr(String(e.message || e)));
  useEffect(() => { load(); }, []);
  return (
    <div>
      <h1>烫迹</h1>
      <p className="lead">升档、阶梯停留、松回灰签、半截回退、许写、加压、急冷事件流水。强制阶梯侧的中间降频必须能在本页或档位史核到。</p>
      {err && <div className="err">{err}</div>}
      <div className="card">
        <div className="table-wrap">
          <table>
            <thead><tr><th>种类</th><th>详情</th><th>时间</th></tr></thead>
            <tbody>
              {(data?.事件 || []).map((r) => (
                <tr key={r.id}>
                  <td><span className={KIND_CLASS[r.kind] || "tag-mini"}>{r.kind}</span></td>
                  <td>{r.detail}</td>
                  <td className="muted">{r.at}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      <div className="row"><button onClick={load}>刷新</button></div>
    </div>
  );
}
