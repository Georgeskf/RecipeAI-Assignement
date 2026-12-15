// The neighbourhood of a node drawn with Cytoscape.js: rings by distance from the center node, nodes
// coloured by type. Click a node or an edge to see it in the side panel; double-click a node to make it
// the center.

import cytoscape, { type Core } from "cytoscape";
import { useEffect, useRef } from "react";
import type { GraphNeighbors } from "../api";
import { toElements } from "../graph";

const EDGE_LABELS_UP_TO = 60;      // more edge labels than this are unreadable

interface Props {
  data: GraphNeighbors;
  onNode: (id: number) => void;
  onEdge: (id: number) => void;
  onCenter: (id: number) => void;
}

export default function GraphView({ data, onNode, onEdge, onCenter }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const handlers = useRef({ onNode, onEdge, onCenter });
  handlers.current = { onNode, onEdge, onCenter };

  useEffect(() => {
    if (!box.current) return;
    const cy: Core = cytoscape({
      container: box.current,
      elements: toElements(data, data.edges.length <= EDGE_LABELS_UP_TO),
      wheelSensitivity: 0.3,
      style: [
        {
          selector: "node",
          style: {
            "background-color": "data(color)", label: "data(label)", "font-size": 10, color: "#1f2328",
            "text-valign": "bottom", "text-margin-y": 3, width: 18, height: 18,
            "text-wrap": "ellipsis", "text-max-width": "120px",
          },
        },
        { selector: "node[?center]", style: { width: 34, height: 34, "font-size": 13, "font-weight": "bold",
                                               "border-width": 3, "border-color": "#1f2328" } },
        { selector: "node:selected", style: { "border-width": 3, "border-color": "#f59e0b" } },
        {
          selector: "edge",
          style: {
            width: 1.5, "line-color": "#b8c0cc", "target-arrow-color": "#b8c0cc", "target-arrow-shape": "triangle",
            "curve-style": "bezier", label: "data(label)", "font-size": 8, color: "#667085",
            "text-rotation": "autorotate", "text-background-color": "#fff", "text-background-opacity": 0.8,
          },
        },
        { selector: "edge:selected", style: { width: 3, "line-color": "#f59e0b", "target-arrow-color": "#f59e0b" } },
      ],
      layout: {
        name: "concentric",
        concentric: (node) => 10 - Number(node.data("depth")),
        levelWidth: () => 1,
        minNodeSpacing: 18,
        animate: false,
      },
    });
    cy.on("tap", "node", (e) => handlers.current.onNode(Number(e.target.data("nodeId"))));
    cy.on("tap", "edge", (e) => handlers.current.onEdge(Number(e.target.data("edgeId"))));
    cy.on("dbltap", "node", (e) => handlers.current.onCenter(Number(e.target.data("nodeId"))));
    return () => cy.destroy();
  }, [data]);

  return <div ref={box} className="graph-canvas" />;
}
