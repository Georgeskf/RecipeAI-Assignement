// The cleaned content: each block becomes a normal React element (text is never inserted as HTML).

import type { Block } from "../api";

export default function Blocks({ blocks }: { blocks: Block[] }) {
  return <div className="blocks">{blocks.map((b, i) => <BlockView key={i} block={b} />)}</div>;
}

function BlockView({ block }: { block: Block }) {
  switch (block.type) {
    case "heading": {
      const level = Math.min(Math.max(block.level + 1, 2), 6);   // the page title is the h1
      const Tag = `h${level}` as "h2";
      return <Tag>{block.text}</Tag>;
    }
    case "paragraph":
      return <p className="preline">{block.text}</p>;
    case "list":
      return block.ordered ? (
        <ol>{block.items.map((item, i) => <li key={i}>{item}</li>)}</ol>
      ) : (
        <ul>{block.items.map((item, i) => <li key={i}>{item}</li>)}</ul>
      );
    case "table":
      return (
        <table className="content-table">
          {block.caption && <caption>{block.caption}</caption>}
          {block.header && block.header.length > 0 && (
            <thead><tr>{block.header.map((h, i) => <th key={i}>{h}</th>)}</tr></thead>
          )}
          <tbody>
            {block.rows.map((row, r) => <tr key={r}>{row.map((cell, c) => <td key={c}>{cell}</td>)}</tr>)}
          </tbody>
        </table>
      );
    case "code":
      return <pre>{block.text}</pre>;
    default:
      return null;
  }
}
