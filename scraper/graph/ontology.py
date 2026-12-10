"""The knowledge graph ontology (Phase 2, Task 7) in code; the rules are explained in graph/ontology.md.

- NODE_TYPES / EDGE_TYPES: what the graph may contain, which node types an edge may connect, and which
  properties each type may have.
- normalize_name(): the identity key of a node (lowercase, single spaces, last word singular).
- validate_extraction(): checks what the LLM extracted from one chunk. Valid nodes and edges are kept;
  everything else is dropped with a reason and never stored.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

NODE_TYPES: dict[str, set[str]] = {           # type -> allowed properties
    "Recipe": set(),
    "Ingredient": {"scientific_name", "description"},
    "Region": set(),
    "Technique": set(),
    "Equipment": set(),
    "Diet": set(),
}


@dataclass(frozen=True)
class EdgeType:
    sources: frozenset[str]
    targets: frozenset[str]
    properties: frozenset[str] = frozenset()
    extracted: bool = True                     # False: built from data by the code, not by the LLM


def _edge(sources: str, targets: str, properties: str = "", extracted: bool = True) -> EdgeType:
    return EdgeType(frozenset(sources.split()), frozenset(targets.split()), frozenset(properties.split()),
                    extracted)


EDGE_TYPES: dict[str, EdgeType] = {
    "USES": _edge("Recipe", "Ingredient", "quantity unit preparation"),
    "PRODUCES": _edge("Recipe", "Ingredient", "quantity unit"),
    "FROM_REGION": _edge("Recipe", "Region"),
    "USES_TECHNIQUE": _edge("Recipe", "Technique"),
    "NEEDS_EQUIPMENT": _edge("Recipe", "Equipment"),
    "SUITS_DIET": _edge("Recipe", "Diet"),
    "MADE_FROM": _edge("Ingredient", "Ingredient"),
    "VARIANT_OF": _edge("Ingredient", "Ingredient"),
    "ORIGINATES_IN": _edge("Ingredient", "Region"),
    "LINKS_TO": _edge("Recipe", "Recipe Ingredient", extracted=False),   # from the Phase 1 links table
}

EXTRACTED_EDGES = sorted(name for name, e in EDGE_TYPES.items() if e.extracted)

# Words that end in "s" in the singular.
_KEEP_S = {"hummus", "couscous", "molasses", "asparagus", "citrus", "swiss", "brussels", "grits", "oats",
           "series", "species", "bitters", "greens"}


def _singular(word: str) -> str:
    if word in _KEEP_S or len(word) <= 3 or word.endswith(("ss", "us", "is")):
        return word
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"                 # berries -> berry
    if word.endswith("oes"):
        return word[:-2]                       # tomatoes -> tomato
    if word.endswith(("ches", "shes", "xes")):
        return word[:-2]                       # peaches -> peach, radishes -> radish
    if word.endswith("s"):
        return word[:-1]
    return word


def normalize_name(name: str) -> str:
    """Identity key of a node (except Recipes, keyed by URL): 'Chickpeas ' -> 'chickpea'."""
    text = unicodedata.normalize("NFKC", name).lower().replace("’", "'")
    text = re.sub(r"\s+", " ", text).strip(" .,;:-")
    if not text:
        return ""
    words = text.split(" ")
    words[-1] = _singular(words[-1])
    return " ".join(words)


def _comparable(text: str) -> str:
    """Letters and digits only, to check that a quote is in the chunk ('Yield | 1 cup' ~ 'Yield 1 cup')."""
    text = unicodedata.normalize("NFKC", text).lower()
    return " ".join(re.findall(r"\w+", text))


def quote_in(quote: str, chunk_text: str) -> bool:
    q = _comparable(quote)
    return bool(q) and q in _comparable(chunk_text)


# ---------------------------------------------------------------- the LLM's reply for one chunk

class _Item(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ExtractedNode(_Item):
    id: str = Field(min_length=1, max_length=40)
    type: str
    name: str = Field(min_length=1, max_length=200)
    aliases: list[str] = Field(default_factory=list)
    properties: dict[str, str] = Field(default_factory=dict)
    quote: str | None = None


class ExtractedEdge(_Item):
    source: str
    target: str
    type: str
    properties: dict[str, str] = Field(default_factory=dict)
    quote: str = Field(min_length=1)


class Extraction(_Item):
    nodes: list[ExtractedNode] = Field(default_factory=list)
    edges: list[ExtractedEdge] = Field(default_factory=list)


@dataclass
class Validated:
    nodes: list[ExtractedNode] = field(default_factory=list)
    edges: list[ExtractedEdge] = field(default_factory=list)
    rejected: list[dict[str, Any]] = field(default_factory=list)    # {"item": ..., "reason": ...}

    def reject(self, item: Any, reason: str) -> None:
        self.rejected.append({"item": item if isinstance(item, dict) else item.model_dump(),
                              "reason": reason})


def _clean_properties(props: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in props.items() if v not in ("", None)}


def validate_extraction(data: Any, chunk_text: str, *, recipe: str | None = None) -> Validated:
    """Keep what follows the ontology; drop the rest with a reason.

    `data` is the parsed JSON from the LLM; `chunk_text` the chunk it was extracted from (every quote must
    be in it); `recipe` the name of the recipe the chunk is about (the only Recipe node allowed), or None
    when the chunk is not about a recipe (an ingredient page): then no Recipe node is allowed.
    """
    out = Validated()
    if not isinstance(data, dict):
        out.reject({"reply": str(data)[:200]}, "the reply is not a JSON object")
        return out

    nodes: dict[str, ExtractedNode] = {}
    for raw in data.get("nodes") or []:
        try:
            node = ExtractedNode.model_validate(raw)
        except ValidationError as exc:
            out.reject(raw if isinstance(raw, dict) else {"node": raw}, f"bad node: {exc.errors()[0]['msg']}")
            continue
        node.properties = _clean_properties(node.properties)
        reason = _node_problem(node, chunk_text, recipe, nodes)
        if reason:
            out.reject(node, reason)
            continue
        node.aliases = [a for a in dict.fromkeys(node.aliases)
                        if normalize_name(a) and normalize_name(a) != normalize_name(node.name)]
        nodes[node.id] = node
        out.nodes.append(node)

    seen: set[tuple[str, str, str]] = set()
    for raw in data.get("edges") or []:
        try:
            edge = ExtractedEdge.model_validate(raw)
        except ValidationError as exc:
            out.reject(raw if isinstance(raw, dict) else {"edge": raw}, f"bad edge: {exc.errors()[0]['msg']}")
            continue
        edge.properties = _clean_properties(edge.properties)
        reason = _edge_problem(edge, chunk_text, nodes)
        if not reason and (edge.source, edge.target, edge.type) in seen:
            reason = "duplicate edge"
        if reason:
            out.reject(edge, reason)
            continue
        seen.add((edge.source, edge.target, edge.type))
        out.edges.append(edge)
    return out


def _node_problem(node: ExtractedNode, chunk_text: str, recipe: str | None,
                  nodes: dict[str, ExtractedNode]) -> str | None:
    if node.type not in NODE_TYPES:
        return f"unknown node type {node.type!r}"
    if node.id in nodes:
        return f"node id {node.id!r} used twice"
    if not normalize_name(node.name):
        return "empty name"
    extra = set(node.properties) - NODE_TYPES[node.type]
    if extra:
        return f"{node.type} has no property {sorted(extra)[0]!r}"
    if node.properties and not (node.quote and quote_in(node.quote, chunk_text)):
        return "properties without a quote from the chunk"
    if node.type == "Recipe":
        if recipe is None:
            return "this chunk is not about a recipe"
        if normalize_name(node.name) != normalize_name(recipe):
            return f"other recipe {node.name!r} (only {recipe!r} may be created)"
    return None


def _edge_problem(edge: ExtractedEdge, chunk_text: str, nodes: dict[str, ExtractedNode]) -> str | None:
    kind = EDGE_TYPES.get(edge.type)
    if kind is None or not kind.extracted:
        return f"unknown edge type {edge.type!r}"
    source, target = nodes.get(edge.source), nodes.get(edge.target)
    if source is None or target is None:
        return f"unknown node id {edge.source if source is None else edge.target!r}"
    if source.type not in kind.sources or target.type not in kind.targets:
        return f"{edge.type} cannot go from {source.type} to {target.type}"
    if edge.source == edge.target:
        return "edge from a node to itself"
    extra = set(edge.properties) - kind.properties
    if extra:
        return f"{edge.type} has no property {sorted(extra)[0]!r}"
    if not quote_in(edge.quote, chunk_text):
        return "quote not found in the chunk"
    return None
