import { describe, expect, it } from "vitest";
import type { GraphNeighbors } from "./api";
import { answerParts, edgeText, toElements, typeColor } from "./graph";

describe("graph helpers", () => {
  it("writes an edge with its amount", () => {
    expect(edgeText({ type: "USES", properties: { quantity: "2", unit: "cups", preparation: "sifted" } }))
      .toBe("USES 2 cups (sifted)");
    expect(edgeText({ type: "LINKS_TO", properties: {} })).toBe("LINKS_TO");
  });

  it("splits an answer into text and citation markers", () => {
    expect(answerParts("Use tahini [1][3]. Blend.")).toEqual([
      { text: "Use tahini " }, { cite: 1 }, { cite: 3 }, { text: ". Blend." },
    ]);
    expect(answerParts("No markers")).toEqual([{ text: "No markers" }]);
  });

  it("turns neighbors into Cytoscape elements", () => {
    const g: GraphNeighbors = {
      center: 1, depth: 1, reached: 2, truncated: false,
      nodes: [
        { id: 1, type: "Recipe", name: "Hummus", page_id: 3, site: "wikibooks", depth: 0 },
        { id: 2, type: "Ingredient", name: "tahini", page_id: null, site: null, depth: 1 },
      ],
      edges: [{ id: 9, source: 1, target: 2, type: "USES", properties: { quantity: "3", unit: "tbsp" },
                n_evidence: 1, evidence: null }],
    };
    const [hummus, tahini, uses] = toElements(g, true);
    expect(hummus.data).toMatchObject({ id: "n1", center: true, color: typeColor("Recipe") });
    expect(tahini.data.center).toBe(false);
    expect(uses.data).toMatchObject({ source: "n1", target: "n2", label: "USES 3 tbsp" });
    expect(toElements(g, false)[2].data.label).toBe("");
  });
});
