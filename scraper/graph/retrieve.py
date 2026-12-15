"""Graph retrieval (Phase 2, Task 10): from a question to the facts of the graph that can answer it.

    1. seeds    the recipes the question names ("Apple Pie I", "baba ganoush"): their names, word for word,
                or without the part in brackets ("Canjeero" for "Canjeero (Somali Pancake)").
                Several recipes with one name (ten "Hummus"): a site the question names (Wikibooks,
                EatFresh, RecipeRadar) and then the pages hybrid search ranks first decide. The other
                names in the question that are nodes or aliases (tahini, Nigeria, vegan) are "mentioned".
    2. walk     WITH RECURSIVE from the recipes (or from the mentioned nodes when no recipe is named), up
                to HOPS edges, both ways. Edges that many recipes share (USES, NEEDS_EQUIPMENT, LINKS_TO,
                ...) are only followed backwards on the first step: from cinnamon to its varieties, not
                to the 300 other recipes that use cinnamon.
    3. facts    every edge reached becomes a sentence ("Apple Pie II uses 4 McIntosh apples") with one of
                its evidence rows (page, version, quote); the properties of the nodes reached too
                ("utazi: scientific name Gongronema latifolium"). Ranked by distance, the names and words
                of the question and their similarity to it; at most MAX_FACTS, of which up to a third are
                kept for facts two edges away, so a recipe with 40 ingredients does not push out the
                second hop (8 Desserts in 1 Pan -> Homemade Mixed Spice -> allspice).

Each fact keeps the chunk it was extracted from, so an answer built on it cites a page like a RAG answer.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.engine import Engine

from ..db.session import get_engine, session_scope
from .ontology import normalize_name

HOPS = 2
MAX_FACTS = 40
CANDIDATES = 200            # facts ranked by their vector (the best by distance and names first)
SIMILARITY_WEIGHT = 8.0
MENTION_WEIGHT = 1.0        # a fact about a name the question uses (tahini, Nigeria)
WORD_WEIGHT = 0.4           # each word of the question in the fact or its quote (leaves, scientific)
SAME_NAME = 2               # recipes kept when several have the name the question uses
FAR_SHARE = 3               # up to 1/3 of the places are kept for facts 2 edges away
FAN_IN = ["USES", "NEEDS_EQUIPMENT", "SUITS_DIET", "FROM_REGION", "LINKS_TO", "USES_TECHNIQUE"]
SITES = {"wikibooks": "wikibooks", "eatfresh": "eatfresh", "reciperadar": "reciperadar"}
MENTION_TYPES = ("Ingredient", "Region", "Diet")
# Words of a question that are not names worth looking up alone.
_STOP = set("""a an the of and or in on to for with from by at is are was be it its this that these those
which what who how much many long does do did can should could would will same other another each own
recipe recipes use uses used using make makes made page cookbook kind type spice spices most common
according""".split())


@dataclass
class Seed:
    node_id: int
    type: str
    name: str


@dataclass
class Fact:
    text: str                       # "Apple Pie II uses 4 McIntosh apples"
    quote: str                      # what the page says
    chunk_id: int
    document_id: int
    url: str
    version: int
    heading_path: list[str]
    source_url: str | None
    hops: int
    score: float = 0.0
    edge_id: int | None = None
    node_id: int | None = None      # the node the fact is about (an edge's source), to show it in the graph


@dataclass
class Retrieved:
    recipes: list[Seed] = field(default_factory=list)
    mentioned: list[Seed] = field(default_factory=list)
    facts: list[Fact] = field(default_factory=list)
    edges_walked: int = 0


def _tokens(text_: str) -> list[str]:
    text_ = unicodedata.normalize("NFKC", text_).lower().replace("’", "'")
    return re.findall(r"[a-z0-9]+(?:['-][a-z0-9]+)*", text_)


def _spans(tokens: list[str], names: dict[tuple[str, ...], list], longest: int, taken: set[int]
           ) -> list[tuple[tuple[str, ...], list]]:
    """Token sequences of the question found in `names`, longest first, without overlaps."""
    found = []
    for size in range(min(longest, len(tokens)), 0, -1):
        for start in range(len(tokens) - size + 1):
            span = set(range(start, start + size))
            key = tuple(tokens[start:start + size])
            if key in names and not span & taken:
                found.append((key, names[key]))
                taken |= span
    return found


def find_seeds(question: str, *, engine: Engine, hit_documents: list[int] | None = None
               ) -> tuple[list[Seed], list[Seed]]:
    """(recipes named in the question, other nodes mentioned in it). `hit_documents`: the documents hybrid
    search ranks first, to choose between recipes of one name."""
    tokens = _tokens(question)
    sites = {SITES[t] for t in tokens if t in SITES} | ({"reciperadar"} if "recipe radar" in
                                                       " ".join(tokens) else set())
    with session_scope(engine) as s:
        pages = dict(s.execute(text("SELECT id, page_id FROM documents WHERE id = ANY(:ids)"),
                               {"ids": hit_documents or []}).all())
        rank: dict[int, int] = {}
        for i, doc in enumerate(hit_documents or []):
            if doc in pages:
                rank.setdefault(pages[doc], i)
        rows = s.execute(text("SELECT id, name, page_id, site_id FROM kg_node WHERE type = 'Recipe'")).all()
        by_name: dict[tuple[str, ...], list] = {}
        for row in rows:
            short = re.sub(r"\s*\([^)]*\)", "", row.name)      # "Canjeero (Somali Pancake)" -> "Canjeero"
            for name in {tuple(_tokens(row.name)), tuple(_tokens(short))}:
                if len(" ".join(name)) >= 4:
                    by_name.setdefault(name, []).append(row)
        taken: set[int] = set()
        recipes = []
        for _, nodes in _spans(tokens, by_name, max(map(len, by_name), default=1), taken):
            if sites and any(n.site_id in sites for n in nodes):
                nodes = [n for n in nodes if n.site_id in sites]
            nodes = sorted(nodes, key=lambda n: (rank.get(n.page_id, len(rank)), n.id))[:SAME_NAME]
            recipes += [Seed(n.id, "Recipe", n.name) for n in nodes]

        grams = {}
        for size in range(4, 0, -1):
            for start in range(len(tokens) - size + 1):
                words = tokens[start:start + size]
                if size == 1 and (words[0] in _STOP or len(words[0]) < 3):
                    continue
                span = tuple(range(start, start + size))
                grams.setdefault(normalize_name(" ".join(words)), set()).add(span)
        keys = list(grams)
        found = s.execute(text("""
            SELECT n.key, n.id, n.type, n.name FROM kg_node n
            WHERE n.type = ANY(:types) AND n.key = ANY(:keys)
            UNION ALL
            SELECT a.key, n.id, n.type, n.name FROM kg_alias a JOIN kg_node n ON n.id = a.node_id
            WHERE a.type = ANY(:types) AND a.key = ANY(:keys)"""),
            {"types": list(MENTION_TYPES), "keys": keys}).all() if keys else []
    by_key: dict[tuple[str, ...], list] = {}
    for key, node_id, type_, name in found:
        for span in grams[key]:
            by_key.setdefault(tuple(tokens[i] for i in span), []).append(Seed(node_id, type_, name))
    mentioned = []
    for _, seeds in _spans(tokens, by_key, 4, taken):
        mentioned += [seed for seed in seeds if seed.node_id not in {m.node_id for m in mentioned}]
    return recipes, mentioned


WALK = text("""
WITH RECURSIVE
steps AS (
    SELECT id, source_id AS here, target_id AS there, type, true AS forward FROM kg_edge
    UNION ALL
    SELECT id, target_id, source_id, type, false FROM kg_edge
),
walk(node_id, depth, path, edge_id) AS (
    SELECT n.id, 0, ARRAY[n.id], NULL::bigint FROM kg_node n WHERE n.id = ANY(:seeds)
    UNION ALL
    SELECT s.there, w.depth + 1, w.path || s.there, s.id
    FROM walk w JOIN steps s ON s.here = w.node_id
    WHERE w.depth < :hops
      AND NOT s.there = ANY(w.path)
      AND (s.forward OR w.depth = 0 OR NOT s.type = ANY(:fan_in))
)
SELECT edge_id, min(depth) AS hops FROM walk WHERE edge_id IS NOT NULL GROUP BY edge_id
ORDER BY min(depth), edge_id LIMIT :limit
""")

EDGES = text("""
SELECT e.id, e.type, e.properties, s.id AS sid, s.name AS sname, t.id AS tid, t.name AS tname,
       t.type AS ttype, ev.quote, ev.chunk_id, ev.document_id, ev.url, ev.version, c.heading_path,
       c.source_url
FROM kg_edge e
JOIN kg_node s ON s.id = e.source_id
JOIN kg_node t ON t.id = e.target_id
JOIN LATERAL (SELECT * FROM kg_evidence v WHERE v.edge_id = e.id ORDER BY v.id DESC LIMIT 1) ev ON true
JOIN chunks c ON c.id = ev.chunk_id
WHERE e.id = ANY(:ids)
""")

# A node property is cited from a chunk of the node that holds the value (the ingredient page), not from
# any recipe that mentions the ingredient; with no such chunk the property is not used.
PROPERTIES = text("""
SELECT n.id, n.name, p.key, p.value, ev.chunk_id, ev.document_id, ev.url, ev.version, ev.heading_path,
       ev.source_url, ev.text
FROM kg_node n
CROSS JOIN LATERAL jsonb_each_text(n.properties) p
JOIN LATERAL (SELECT v.chunk_id, v.document_id, v.url, v.version, c.heading_path, c.source_url, c.text
              FROM kg_evidence v JOIN chunks c ON c.id = v.chunk_id
              WHERE v.node_id = n.id AND strpos(lower(c.text), lower(p.value)) > 0
              ORDER BY v.id DESC LIMIT 1) ev ON true
WHERE n.id = ANY(:ids) AND p.key IN ('scientific_name', 'description')
""")


def edge_sentence(type_: str, source: str, target: str, properties: dict) -> str:
    amount = " ".join(p for p in (properties.get("quantity"), properties.get("unit")) if p)
    preparation = f" ({properties['preparation']})" if properties.get("preparation") else ""
    what = f"{amount} {target}".strip()
    return {
        "USES": f"{source} uses {what}{preparation}",
        "PRODUCES": f"{source} makes {what}",
        "FROM_REGION": f"{source} is a dish from {target}",
        "USES_TECHNIQUE": f"{source} uses the technique {target}",
        "NEEDS_EQUIPMENT": f"{source} needs {target}",
        "SUITS_DIET": f"{source} suits the diet {target}",
        "MADE_FROM": f"{source} is made from {target}",
        "VARIANT_OF": f"{source} is a variety of {target}",
        "ORIGINATES_IN": f"{source} comes from {target}",
        "LINKS_TO": f"The {source} page links to the {target} page",
    }.get(type_, f"{source} {type_} {target}")


def _around(chunk_text: str, value: str, width: int = 120) -> str:
    """The chunk's words around the value: what the page says."""
    one_line = " ".join(chunk_text.split())
    at = one_line.lower().find(" ".join(value.split()).lower())
    if at < 0:
        return value
    start, end = max(0, at - width), min(len(one_line), at + len(value) + width)
    return ("…" if start else "") + one_line[start:end].strip() + ("…" if end < len(one_line) else "")


def retrieve(question: str, *, engine: Engine | None = None, hit_documents: list[int] | None = None,
             hops: int = HOPS, max_facts: int = MAX_FACTS,
             similarity: Callable[[list[str]], list[float]] | None = None) -> Retrieved:
    """`similarity(sentences)`: how close each fact sentence is to the question (cosine of their vectors);
    it ranks the facts together with the distance and the names the question mentions."""
    engine = engine or get_engine()
    recipes, mentioned = find_seeds(question, engine=engine, hit_documents=hit_documents)
    out = Retrieved(recipes, mentioned)
    seeds = [s.node_id for s in recipes] or [s.node_id for s in mentioned]
    if not seeds:
        return out
    named = {s.node_id for s in recipes} | {s.node_id for s in mentioned}
    with session_scope(engine) as s:
        walked = dict(s.execute(WALK, {"seeds": seeds, "hops": hops, "fan_in": FAN_IN, "limit": 3000}).all())
        out.edges_walked = len(walked)
        edges = s.execute(EDGES, {"ids": list(walked)}).all() if walked else []
        reached = {}
        for e in edges:
            for node in (e.sid, e.tid):
                reached[node] = min(reached.get(node, hops), walked[e.id])
        for seed in seeds:
            reached[seed] = 0
        props = s.execute(PROPERTIES, {"ids": list(reached)}).all()

    facts = []
    for e in edges:
        hop = walked[e.id]
        about_named = (e.tid in named) + (e.sid in named and e.sid not in seeds)
        score = (2.0 if hop == 1 else 1.0) + MENTION_WEIGHT * about_named + (0.5 if e.properties else 0.0)
        facts.append(Fact(edge_sentence(e.type, e.sname, e.tname, e.properties), e.quote, e.chunk_id,
                          e.document_id, e.url, e.version, e.heading_path, e.source_url, hop, score,
                          edge_id=e.id, node_id=e.sid))
    for p in props:
        hop = reached.get(p.id, hops)
        score = (2.5 if hop <= 1 else 1.5) + MENTION_WEIGHT * (p.id in named)
        sentence = f"{p.name}: " + (f"scientific name {p.value}" if p.key == "scientific_name" else p.value)
        # what the page of a node says is one step further than the node (utazi -> the Utazi page)
        facts.append(Fact(sentence, _around(p.text, p.value), p.chunk_id, p.document_id, p.url, p.version,
                          p.heading_path, p.source_url, hop + (p.id not in seeds), score, node_id=p.id))
    words = {w for w in _tokens(question) if w not in _STOP and len(w) >= 4}
    for fact in facts:
        fact.score += WORD_WEIGHT * len(words & set(_tokens(f"{fact.text} {fact.quote}")))
    facts.sort(key=lambda f: (-f.score, f.hops, f.text))
    facts = facts[:CANDIDATES]
    if similarity is not None and facts:
        for fact, cosine in zip(facts, similarity([f.text for f in facts]), strict=True):
            fact.score += SIMILARITY_WEIGHT * cosine
        facts.sort(key=lambda f: (-f.score, f.hops, f.text))
    near, far = [f for f in facts if f.hops <= 1], [f for f in facts if f.hops > 1]
    chosen = near[:max_facts - min(len(far), max_facts // FAR_SHARE)]
    chosen += far[:max_facts - len(chosen)]
    out.facts = sorted(chosen, key=lambda f: (-f.score, f.hops, f.text))
    return out
