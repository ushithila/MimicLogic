export const NAMES = {
  is_mimic: "Accusations", not_mimic: "Vouching for a chest", either_one: "One or the other",
  same_kind: "Matching pairs", if_then: "If … then clues", next_to: "Neighbour clues",
  pattern: "Shape clues", betrayer: "Truthful mimics", confused: "Lying normals",
};

const HELP = {
  is_mimic: "Clues that say a chest is a mimic",
  not_mimic: "Clues that say a chest is not a mimic",
  either_one: "Exactly one of two chests is a mimic",
  same_kind: "Two chests are both mimics or both normal",
  if_then: "If one chest is a mimic, then another is",
  next_to: "A chest is next to a mimic",
  pattern: "The mimics form a row, column, diagonal or L shape",
  betrayer: "Tagged chests: mimics that tell the truth",
  confused: "Tagged chests: normal chests that lie",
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