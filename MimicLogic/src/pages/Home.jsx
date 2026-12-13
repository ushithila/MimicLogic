import { Bars } from "../ui";

export default function Home({ stats, inPlay, onPlay, onNew, go, onRules }) {
  return (
    <div className="home">
      <div className="hero">
        <p className="k">A logic puzzle game</p>
        <h1>Mimic Logic</h1>
        <p className="mut big">Normal chests tell the truth. Mimics lie. Work out which is which, then open only the safe ones.</p>
        <div className="stack">
          <button className="btn pri" onClick={onPlay}>{inPlay || stats?.played ? "Continue" : "Play"}</button>
          <button className="btn" onClick={onNew}>New game</button>
          <button className="btn" onClick={() => go("settings")}>Logic settings</button>
          <button className="btn" onClick={onRules}>Rules</button>
        </div>
      </div>
      <aside className="card">
        <h3>Your skills</h3>
        <p className="mut sm">{stats ? `${stats.correct}/${stats.played} correct · streak ${stats.streak}` : "Connecting…"}</p>
        <Bars skills={stats?.skills} />
      </aside>
    </div>
  );
}