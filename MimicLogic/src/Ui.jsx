export const NAMES = {
  is_mimic: "Is a mimic", not_mimic: "Not a mimic", either_one: "Exactly one",
  same_kind: "Same kind", if_then: "If … then", next_to: "Next to", pattern: "Patterns",
};

export function Bars({ skills }) {
  const rows = Object.entries(skills || {});
  if (!rows.length) return <p className="mut sm">Solve a room to start your skill bars.</p>;
  return rows.map(([k, v]) => (
    <div className="row" key={k}>
      <span style={{ width: 118 }}>{NAMES[k] || k}</span>
      <div className="bar"><i style={{ width: `${v}%` }} /></div>
      <span className="mut" style={{ width: 30, textAlign: "right" }}>{v}</span>
    </div>
  ));
}