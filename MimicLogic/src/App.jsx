import { useEffect, useState } from "react";
import { api } from "./api";
import Home from "./pages/Home";
import Room from "./pages/Room";
import Result from "./pages/Result";
import Settings from "./pages/Settings";

export default function App() {
  const [page, setPage] = useState("home");
  const [stats, setStats] = useState(null);
  const [room, setRoom] = useState(null);       // the room in play (kept while you visit the menu)
  const [result, setResult] = useState(null);
  const [rules, setRules] = useState([]);
  const [error, setError] = useState("");

  const guard = (fn) => async (...a) => {
    setError("");
    try { await fn(...a); } catch (e) { setError(e.message); }
  };
  const refresh = guard(async () => setStats(await api.state()));
  useEffect(() => { refresh(); }, []);

  const inPlay = room && !result;
  const nextRoom = guard(async () => { setResult(null); setRoom(await api.nextRoom()); setPage("room"); });
  const play = () => (inPlay ? setPage("room") : nextRoom());
  const newGame = guard(async () => { await api.newGame(); setRoom(null); setResult(null); await refresh(); });
  const done = (r) => { setResult(r); setPage("result"); refresh(); };
  const showRules = guard(async () => { setRules(await api.rules()); setPage("rules"); });

  return (
    <main>
      {error && <p className="err" role="alert">{error}</p>}
      {page === "home" && (
        <Home stats={stats} inPlay={inPlay} onPlay={play} onNew={newGame} go={setPage} onRules={showRules} />
      )}
      {inPlay && (
        <div hidden={page !== "room"}>
          <Room key={room.id} room={room} go={setPage} onRules={showRules} onResult={done} />
        </div>
      )}
      {page === "result" && result && <Result result={result} stats={stats} onNext={nextRoom} go={setPage} />}
      {page === "settings" && <Settings go={setPage} />}
      {page === "rules" && (
        <div className="rules">
          <pre>{rules.join("\n")}</pre>
          <button className="btn pri" onClick={() => setPage(inPlay ? "room" : "home")}>Back</button>
        </div>
      )}
    </main>
  );
}