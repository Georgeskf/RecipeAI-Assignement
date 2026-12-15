// Helpers for the Ask page and the graph view (tested in graph.test.ts).

import type { GraphEdge, GraphNeighbors } from "./api";

/** One colour per node type (graph/ontology.md). */
export const TYPE_COLORS: Record<string, string> = {
  Recipe: "#2f6fde",
  Ingredient: "#1a7f37",
  Region: "#b25e00",
  Technique: "#7c3aed",
  Equipment: "#667085",
  Diet: "#c2185b",
};

export function typeColor(type: string): string {
  return TYPE_COLORS[type] ?? "#344054";
}

/** "USES" + {quantity: "2", unit: "cups", preparation: "sifted"} -> "USES 2 cups (sifted)". */
export function edgeText(edge: Pick<GraphEdge, "type" | "properties">): string {
  const p = edge.properties ?? {};
  const amount = [p.quantity, p.unit].filter(Boolean).join(" ");
  const extra = p.preparation ? ` (${p.preparation})` : "";
  return [edge.type, amount].filter(Boolean).join(" ") + extra;
}

export type AnswerPart = { text: string } | { cite: number };

/** "Use tahini [1][3]." -> text, cite 1, cite 3, text: the [n] markers become links to the citations. */
export function answerParts(answer: string): AnswerPart[] {
  const parts: AnswerPart[] = [];
  let last = 0;
  for (const m of answer.matchAll(/\[(\d+)\]/g)) {
    if (m.index! > last) parts.push({ text: answer.slice(last, m.index) });
    parts.push({ cite: Number(m[1]) });
    last = m.index! + m[0].length;
  }
  if (last < answer.length) parts.push({ text: answer.slice(last) });
  return parts;
}

export interface CyElement {
  group: "nodes" | "edges";
  data: Record<string, string | number | boolean>;
}

/** The API's neighbors as Cytoscape elements: nodes coloured by type, the center marked. */
export function toElements(g: GraphNeighbors, edgeLabels: boolean): CyElement[] {
  const nodes: CyElement[] = g.nodes.map((n) => ({
    group: "nodes",
    data: { id: `n${n.id}`, nodeId: n.id, label: n.name, type: n.type, depth: n.depth, color: typeColor(n.type),
            center: n.id === g.center },
  }));
  const edges: CyElement[] = g.edges.map((e) => ({
    group: "edges",
    data: { id: `e${e.id}`, edgeId: e.id, source: `n${e.source}`, target: `n${e.target}`,
            label: edgeLabels ? edgeText(e) : "" },
  }));
  return [...nodes, ...edges];
}
