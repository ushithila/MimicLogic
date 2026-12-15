const j = async (url, opts) => {
  const r = await fetch(url, opts && { headers: { "Content-Type": "application/json" }, ...opts });
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch {}
    throw new Error(msg);
  }
  return r.json();
};
const post = (url, body) => j(url, { method: "POST", body: body && JSON.stringify(body) });

export const api = {
  state: () => j("/api/state"),
  newGame: () => post("/api/new-game"),
  nextRoom: () => post("/api/room/next"),
  hint: (marks) => post("/api/room/hint", { marks }),
  answer: (mimics, seconds) => post("/api/room/answer", { mimics, seconds }),
  rules: () => j("/api/rules"),
  settings: () => j("/api/settings"),
  toggle: (key) => post(`/api/settings/${key}`),
};