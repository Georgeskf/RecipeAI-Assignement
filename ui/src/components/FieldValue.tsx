// Site-specific fields (ingredients, servings, a RecipeRadar page's recipes, ...) of any shape:
// text and numbers, lists, key/value objects, and lists of objects.

import { label } from "../format";

export default function FieldValue({ value }: { value: unknown }) {
  if (value === null || value === undefined) return <span className="muted">-</span>;
  if (Array.isArray(value)) {
    if (value.every((v) => typeof v !== "object" || v === null)) {
      return <ul className="tight">{value.map((v, i) => <li key={i}>{String(v)}</li>)}</ul>;
    }
    return <div className="nested">{value.map((v, i) => <div key={i} className="nested-item"><FieldValue value={v} /></div>)}</div>;
  }
  if (typeof value === "object") {
    return (
      <dl className="fields">
        {Object.entries(value as Record<string, unknown>).map(([k, v]) => (
          <div key={k}>
            <dt>{label(k)}</dt>
            <dd><FieldValue value={v} /></dd>
          </div>
        ))}
      </dl>
    );
  }
  const text = String(value);
  if (/^https?:\/\//.test(text)) return <a href={text} target="_blank" rel="noopener noreferrer">{text}</a>;
  return <span>{text}</span>;
}
