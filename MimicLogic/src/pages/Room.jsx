import { useRef, useState } from "react";
import { api } from "../api";

const next = (m) => (m === "normal" ? "mimic" : m === "mimic" ? undefined : "normal");

export default function Room({ room, go, onRules, onResult }) {
  const start = useRef(Date.now());
  // tagged chests are marked for the player: a betrayer is a mimic, a confused chest is normal
  const [marks, setMarks] = useState(() => Object.fromEntries(
    room.statements.filter((s) => s.role).map((s) => [s.speaker, s.role === "betrayer" ? "mimic" : "normal"])));
  const [hints, setHints] = useState([]);
  const [left, setLeft] = useState(room.hints_left);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const say = Object.fromEntries(room.statements.map((s) => [s.speaker, s]));
  const at = Object.fromEntries(room.chests.map((c) => [`${c.row},${c.col}`, c]));
  const ids = room.chests.map((c) => c.id);
  const mimics = ids.filter((c) => marks[c] === "mimic");

  const cycle = (c) => {
    if (say[c]?.role) return;
    setMarks((m) => { const n = { ...m }; const v = next(m[c]); v ? (n[c] = v) : delete n[c]; return n; });
  };
  const call = async (fn) => {
    setBusy(true); setErr("");
    try { await fn(); } catch (e) { setErr(e.message); }
    setBusy(false);
  };
  const hint = () => call(async () => {
    const r = await api.hint(marks);
    setHints((h) => [...h, r.hint]); setLeft(r.hints_left);
  });
  const submit = (skip) => call(async () =>
    onResult(await api.answer(skip ? null : mimics, (Date.now() - start.current) / 1000)));

  const cells = [];
  for (let r = 0; r < room.grid.rows; r++) {
    for (let c = 0; c < room.grid.cols; c++) {
      const ch = at[`${r},${c}`];
      if (!ch) { cells.push(<div className="empty" key={`${r}${c}`} />); continue; }
      const s = say[ch.id], m = marks[ch.id];
      cells.push(
        <button key={ch.id} className={`chest ${m || ""}`} onClick={() => cycle(ch.id)} disabled={!!s?.role}>
          <div className="row">
            <span className="letter">{ch.id}</span>
            {s?.role && <span className="chip">{s.role}</span>}
            <span className={`pill ${m || ""}`}>{m === "mimic" ? "Mimic" : m === "normal" ? "Normal" : "Unmarked"}</span>
          </div>
          <p className={s ? "" : "mut"}>{s ? `“${s.text}”` : "Says nothing"}</p>
        </button>
      );
    }
  }

  return (
    <div className="room">
      <div className="row">
        <button className="btn" onClick={() => go("home")}>← Menu</button>
        <h2>Room {room.number}</h2>
        <span className="card tight">Mimics: {room.mimic_count ?? "???"}</span>
      </div>
      <div className="cols">
        <div>
          <div className="grid" style={{ gridTemplateColumns: `repeat(${room.grid.cols}, 1fr)` }}>{cells}</div>
          <p className="mut sm" style={{ marginTop: 16 }}>Click a chest to cycle Normal → Mimic → clear. Tagged chests are marked for you.</p>
          {hints.map((h, i) => <p key={i} className="hint"><b>Hint {i + 1}:</b> {h}</p>)}
        </div>
        <aside className="card side">
          <h3>Your marks</h3>
          <p>Mimic: {mimics.join(", ") || "–"}<br />
            Normal: {ids.filter((c) => marks[c] === "normal").join(", ") || "–"}</p>
          <button className="btn" disabled={busy || !left} onClick={hint}>Hint ({left} left)</button>
          <button className="btn" onClick={onRules}>Rules</button>
          <button className="btn" disabled={busy} onClick={() => submit(true)}>Skip room</button>
          <button className="btn pri" disabled={busy || !mimics.length} onClick={() => submit(false)}>Submit answer</button>
          {err && <p className="err" role="alert">{err}</p>}
        </aside>
      </div>
    </div>
  );
}