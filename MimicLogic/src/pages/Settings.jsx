import { useEffect, useState } from "react";
import { api } from "../api";

export default function Settings({ go }) {
  const [items, setItems] = useState([]);
  const [msg, setMsg] = useState("");
  useEffect(() => { api.settings().then(setItems).catch((e) => setMsg(e.message)); }, []);

  const flip = async (key) => {
    try { const r = await api.toggle(key); setItems(r.settings); setMsg(r.message || ""); }
    catch (e) { setMsg(e.message); }
  };
  const sections = [...new Set(items.map((i) => i.section))];

  return (
    <div className="settings">
      <div className="row">
        <div>
          <h1 style={{ fontSize: 40 }}>Logic settings</h1>
          <p className="mut">Switched-off logic never appears in your rooms.</p>
        </div>
        <button className="btn pri" onClick={() => go("home")}>Back</button>
      </div>
      {msg && <p className="err" role="alert">{msg}</p>}
      <div className="cols2">
        {sections.map((s) => (
          <div className="card" key={s}>
            <p className="k">{s}</p>
            {items.filter((i) => i.section === s).map((i) => (
              <div className="row" key={i.key}>
                <span>{i.label}</span>
                <button role="switch" aria-checked={i.on} aria-label={i.label}
                        className={`sw ${i.on ? "on" : ""}`} onClick={() => flip(i.key)}><i /></button>
              </div>
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}