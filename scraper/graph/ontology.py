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

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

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


def _text_values(value: Any) -> Any:
    """Models write 2 for "2" and null for nothing: keep text values only."""
    if value is None:
        return {}
    if isinstance(value, dict):
        return {k: "" if v is None else str(v) if isinstance(v, int | float) else v for k, v in value.items()}
    return value


class ExtractedNode(_Item):
    id: str = Field(min_length=1, max_length=40)
    type: str
    name: str = Field(min_length=1, max_length=200)
    aliases: list[str] = Field(default_factory=list)
    properties: dict[str, str] = Field(default_factory=dict)
    quote: str | None = None

    _properties = field_validator("properties", mode="before")(_text_values)

    @field_validator("aliases", mode="before")
    @classmethod
    def _no_null_aliases(cls, value: Any) -> Any:
        return [] if value is None else value


class ExtractedEdge(_Item):
    source: str
    target: str
    type: str
    properties: dict[str, str] = Field(default_factory=dict)
    quote: str = Field(min_length=1)

    _properties = field_validator("properties", mode="before")(_text_values)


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


# Measures a "unit" may hold (singular). Anything else in "unit" ("diced", "small") is a preparation.
UNITS = set("""cup c tablespoon tbsp tbs teaspoon tsp g gram kg kilogram mg ml millilitre milliliter l litre
liter dl cl oz ounce fl lb pound pint quart gallon clove can tin jar package packet pkg bag box bottle pinch
dash drop handful bunch sprig stalk stick slice piece head leaf sheet cube whole inch cm scoop glass mug
envelope block fillet strip ear loaf knob splash serving portion""".split())

RECIPE_ID = "r"            # the recipe a chunk is about: added by the code, the model refers to it as "r"


def _lift(raw: Any, fields: set[str], properties: frozenset[str] | set[str], what: str,
          out: Validated) -> Any:
    """Small models put properties next to the fields ({"name": "x", "description": ...}): move a known
    property into "properties", drop other unknown keys (noted in `rejected`), keep the item."""
    if not isinstance(raw, dict):
        return raw
    raw = dict(raw)
    props = dict(raw.get("properties") or {}) if isinstance(raw.get("properties"), dict) else {}
    for key in [k for k in raw if k not in fields]:
        value = raw.pop(key)
        if key in properties:
            props.setdefault(key, value)
        elif value not in (None, "", [], {}):
            out.reject({what: raw.get("name") or raw.get("type"), "field": key, "value": value},
                       f"{what} has no field {key!r}")
    raw["properties"] = props
    return raw


NODE_FIELDS = {"id", "type", "name", "aliases", "properties", "quote"}
EDGE_FIELDS = {"source", "target", "type", "properties", "quote"}


def _words(text: str) -> list[str]:
    return [_singular(w) for w in _comparable(text).split()]


def validate_extraction(data: Any, chunk_text: str, *, recipe: str | None = None) -> Validated:
    """Keep what follows the ontology; drop the rest with a reason.

    `data` is the parsed JSON from the LLM; `chunk_text` the chunk it was extracted from (every quote must
    be in it); `recipe` the name of the recipe the chunk is about (the only Recipe node allowed), or None
    when the chunk is not about a recipe (an ingredient page): then no Recipe node is allowed.

    A node or an edge that breaks a rule is dropped whole. A bad property or alias is dropped alone, so a
    good node does not lose its edges because of one wrong detail. Every drop is listed in `rejected`.
    """
    out = Validated()
    if not isinstance(data, dict):
        out.reject({"reply": str(data)[:200]}, "the reply is not a JSON object")
        return out

    nodes: dict[str, ExtractedNode] = {}
    same: dict[str, str] = {}                                   # model's id for the recipe -> RECIPE_ID
    if recipe is not None:
        nodes[RECIPE_ID] = ExtractedNode(id=RECIPE_ID, type="Recipe", name=recipe)
        out.nodes.append(nodes[RECIPE_ID])
    for raw in data.get("nodes") or []:
        kind = raw.get("type") if isinstance(raw, dict) else None
        raw = _lift(raw, NODE_FIELDS, NODE_TYPES.get(kind, set()) if isinstance(kind, str) else set(),
                    "node", out)
        try:
            node = ExtractedNode.model_validate(raw)
        except ValidationError as exc:
            out.reject(raw if isinstance(raw, dict) else {"node": raw}, f"bad node: {exc.errors()[0]['msg']}")
            continue
        if node.type == "Recipe" and recipe and normalize_name(node.name) == normalize_name(recipe):
            same[node.id] = RECIPE_ID                           # the recipe itself, already there
            continue
        reason = _node_problem(node, recipe, nodes)
        if reason:
            out.reject(node, reason)
            continue
        _check_node_details(node, chunk_text, out)
        nodes[node.id] = node
        out.nodes.append(node)

    seen: set[tuple[str, str, str]] = set()
    for raw in data.get("edges") or []:
        kind = EDGE_TYPES.get(raw.get("type")) if isinstance(raw, dict) and isinstance(raw.get("type"), str) \
            else None
        raw = _lift(raw, EDGE_FIELDS, kind.properties if kind else set(), "edge", out)
        try:
            edge = ExtractedEdge.model_validate(raw)
        except ValidationError as exc:
            out.reject(raw if isinstance(raw, dict) else {"edge": raw}, f"bad edge: {exc.errors()[0]['msg']}")
            continue
        edge.source, edge.target = same.get(edge.source, edge.source), same.get(edge.target, edge.target)
        _requote(edge, nodes, chunk_text, out)
        reason = _edge_problem(edge, chunk_text, nodes)
        if not reason and (edge.source, edge.target, edge.type) in seen:
            reason = "duplicate edge"
        if reason:
            out.reject(edge, reason)
            continue
        _check_edge_properties(edge, nodes[edge.target], out)
        seen.add((edge.source, edge.target, edge.type))
        out.edges.append(edge)
    return out


def _node_problem(node: ExtractedNode, recipe: str | None, nodes: dict[str, ExtractedNode]) -> str | None:
    if node.type not in NODE_TYPES:
        return f"unknown node type {node.type!r}"
    if node.id in nodes:
        return f"node id {node.id!r} used twice"
    if not normalize_name(node.name):
        return "empty name"
    if node.type == "Recipe":
        if recipe is None:
            return "this chunk is not about a recipe"
        if normalize_name(node.name) != normalize_name(recipe):
            return f"other recipe {node.name!r} (only {recipe!r} may be created)"
    return None


def _check_node_details(node: ExtractedNode, chunk_text: str, out: Validated) -> None:
    """Properties must be allowed and written in the chunk (the value itself or the node's quote); aliases
    must be other names of the same thing, not an ingredient line or a more / less specific name."""
    quoted = bool(node.quote) and quote_in(node.quote, chunk_text)
    for name, value in list(node.properties.items()):
        reason = None
        if name not in NODE_TYPES[node.type]:
            reason = f"{node.type} has no property {name!r}"
        elif not value:
            reason = "empty property"
        elif not (quoted or quote_in(value, chunk_text)):
            reason = "property not found in the chunk"
        elif name == "description" and len(value.split()) < 4:
            reason = "description too short"                    # "diced", "1/4 teaspoon": not a description
        if reason:
            del node.properties[name]
            if value:
                out.reject({"node": node.name, "property": name, "value": value}, reason)
    key, words, aliases = normalize_name(node.name), set(_words(node.name)), []
    for alias in dict.fromkeys(node.aliases):
        alias_words = set(_words(alias))
        if not normalize_name(alias) or normalize_name(alias) == key or alias in aliases:
            continue                                            # empty or the node's own name: not an error
        if re.search(r"\d", alias) or len(alias_words) > 4:
            reason = "alias looks like an ingredient line"
        elif words < alias_words or alias_words < words:
            reason = "alias is a more or less specific name"     # 'self-rising flour' is not 'flour'
        else:
            aliases.append(alias)
            continue
        out.reject({"node": node.name, "alias": alias}, reason)
    node.aliases = aliases


def _check_edge_properties(edge: ExtractedEdge, target: ExtractedNode, out: Validated) -> None:
    """Drop unknown properties; take the ingredient's own name out of a unit or a preparation
    ('clove Garlic' -> 'clove', unit 'Celery' -> none)."""
    allowed = EDGE_TYPES[edge.type].properties
    name_words = set(_words(target.name))
    for name, value in list(edge.properties.items()):
        if name not in allowed:
            del edge.properties[name]
            out.reject({"edge": edge.type, "property": name, "value": value}, f"{edge.type} has no property "
                                                                              f"{name!r}")
            continue
        if name in ("unit", "preparation"):
            value = " ".join(w for w in value.split() if _singular(_comparable(w)) not in name_words)
        value = value.strip(" ,;")
        if value:
            edge.properties[name] = value
        else:
            del edge.properties[name]
    unit = edge.properties.get("unit")
    if unit and _singular(_comparable(unit).split(" ")[0]) not in UNITS:   # "diced", "Small, diced"
        del edge.properties["unit"]
        edge.properties["preparation"] = ", ".join(p for p in (unit, edge.properties.get("preparation")) if p)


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
    if not quote_in(edge.quote, chunk_text):
        return "quote not found in the chunk"
    if edge.type in NAMED_IN_QUOTE and not _named(target, edge.quote):
        return "the quote does not name the ingredient"
    return None


# The quote of these edges is an ingredient line, so it must name the ingredient. A model that slips by
# one line ('lentils' with the quote '1 head lettuce') gives the right ingredient the wrong amount.
NAMED_IN_QUOTE = {"USES", "PRODUCES"}


def _requote(edge: ExtractedEdge, nodes: dict[str, ExtractedNode], chunk_text: str, out: Validated) -> None:
    """An ingredient edge whose quote names another ingredient (or a header such as 'Equal parts:') takes
    the one line of the chunk that names its ingredient as quote, without the amount, which came from the
    wrong line. With no such line, or several, the quote stays and the edge is dropped."""
    target = nodes.get(edge.target)
    if edge.type not in NAMED_IN_QUOTE or target is None or _named(target, edge.quote) \
            or not quote_in(edge.quote, chunk_text):
        return
    lines = [line.strip(" -*•\t") for line in chunk_text.splitlines()]
    lines = [line for line in lines if line and len(line) <= 150 and _named(target, line)]
    if len(lines) != 1:
        return
    if edge.properties:
        out.reject({"edge": edge.type, "target": target.name, "quote": edge.quote, **edge.properties},
                   "amount from another line")
    edge.quote, edge.properties = lines[0], {}


def _named(node: ExtractedNode, quote: str) -> bool:
    """The quote holds the last word of the node's name or of one of its aliases
    ('chicken breasts' in '4 boneless chicken breasts', 'garbanzo bean' in '1 can garbanzo beans')."""
    words = set(_words(quote))
    return any((name := _words(n)) and name[-1] in words for n in (node.name, *node.aliases))
