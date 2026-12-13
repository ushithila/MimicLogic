import { Bars } from "../ui";

export default function Result({ result: r, stats, onNext, go }) {
  return (
    <div className="result">
      <div className="main">
        <h1>{r.skipped ? "Skipped." : r.correct ? "Correct!" : "Not quite."}</h1>
        {!r.correct && !r.skipped && <p className="big">{r.message}</p>}
        <p className="big">The mimics were: <b>{r.mimics.join(", ")}</b></p>
        {r.trace?.length > 0 && (
          <div className="card">
            <h3>Step by step</h3>
            <ul className="trace">
              {r.trace.map((l, i) => (
                <li key={i} style={{ marginLeft: (l.length - l.trimStart().length) * 8 }}>{l.trim()}</li>
              ))}
            </ul>
          </div>
        )}
      </div>
      <div className="side">
        <div className="card side">
          <h3>Skills</h3>
          <Bars skills={stats?.skills} />
          {r.plan && <p className="mut sm">{r.plan.message}</p>}
        </div>
        <button className="btn pri" onClick={onNext}>Next room</button>
        <button className="btn" onClick={() => go("home")}>Menu</button>
      </div>
    </div>
  );
}