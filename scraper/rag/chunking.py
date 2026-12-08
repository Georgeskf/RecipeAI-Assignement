"""Cut a document version into chunks for retrieval, following the structure Phase 1 already extracted.

Never a fixed-length character split. Two schemes, compared with the evaluation questions (Part B):

  sections   structure-aware: one chunk per heading section (e.g. "Hummus > Ingredients"). A section
             longer than 400 tokens is cut between blocks; a section shorter than 40 tokens is merged
             with the next one.
  windows    sentence-aware: inside each section, sliding windows of about 150 tokens over whole
             sentences, list items and table rows, overlapping by about 30 tokens.

In both schemes a table is only ever cut between rows (the header is repeated in every part), a list
between items and a paragraph between sentences. A unit that alone exceeds the limit (one huge table
row) stays whole rather than being cut in the middle.

Fields that Phase 1 extracted with selectors are reused instead of being parsed again:
  * a "Recipe facts" chunk (servings, time, calories, diet, categories);
  * RecipeRadar search pages: one chunk per recipe from fields["recipes"] (its blocks are a broken-up
    list of quantities and ingredient names, the fields hold each recipe cleanly).

Every chunk keeps its heading path (title first). The text given to the embedding model is the path
followed by the chunk text, so "2 tablespoons" is still about the hummus ingredients.

Token counts are estimated as words x 1.3 (close for English text; no tokenizer dependency).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any

Block = dict[str, Any]

TOKENS_PER_WORD = 1.3
FACT_FIELDS = [("servings", "Servings"), ("ready_in", "Ready in"), ("time", "Time"), ("calories", "Calories"),
               ("diet", "Diet"), ("categories", "Categories")]
FACTS_HEADING = "Recipe facts"
_NAMESPACE = re.compile(r"^\w+:(?=\S)")          # "Cookbook:Hummus" -> "Hummus" (wiki namespaces)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[\"'“(\[]?[A-Z0-9])")


@dataclass(frozen=True)
class Scheme:
    name: str
    max_tokens: int
    min_tokens: int = 0          # sections: shorter ones are merged with the next
    overlap_tokens: int = 0      # windows: tokens repeated at the start of the next window
    windows: bool = False


SCHEMES: dict[str, Scheme] = {
    "sections": Scheme("sections", max_tokens=400, min_tokens=40),
    "windows": Scheme("windows", max_tokens=150, overlap_tokens=30, windows=True),
}


def count_tokens(text: str) -> int:
    words = len(text.split())
    return max(1, round(words * TOKENS_PER_WORD)) if words else 0


def _fits(words: int, max_tokens: int) -> bool:
    """Limits are checked on word counts, which add up exactly when lines are joined."""
    return words * TOKENS_PER_WORD <= max_tokens


def embedding_text(heading_path: list[str], text: str) -> str:
    """What the embedding model sees: where the chunk is, then what it says."""
    return " > ".join(heading_path) + "\n" + text


@dataclass
class Chunk:
    position: int
    heading_path: list[str]
    text: str
    n_tokens: int
    source_url: str | None = None

    @property
    def embed_text(self) -> str:
        return embedding_text(self.heading_path, self.text)

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.embed_text.encode()).hexdigest()


# --------------------------------------------------------------------------- units

def split_sentences(text: str) -> list[str]:
    return [s for s in (p.strip() for p in _SENTENCE_END.split(text)) if s]


def _pack(lines: list[str], max_tokens: int, header: str | None = None) -> list[str]:
    """Group whole lines into pieces of at most max_tokens; a line is never cut. `header` starts each."""
    pieces, current, size = [], [], 0
    base = len(header.split()) if header else 0
    for line in lines:
        n = len(line.split())
        if current and not _fits(base + size + n, max_tokens):
            pieces.append(current)
            current, size = [], 0
        current.append(line)
        size += n
    if current:
        pieces.append(current)
    return ["\n".join(([header] if header else []) + p) for p in pieces]


def _table_lines(block: Block) -> tuple[str | None, list[str]]:
    header = " | ".join(block["header"]) if block.get("header") else None
    return header, [" | ".join(row) for row in block["rows"] if any(cell for cell in row)]


def block_units(block: Block, max_tokens: int) -> list[str]:
    """A block as pieces of at most max_tokens, each cut only at a sentence, item or row boundary."""
    kind = block["type"]
    if kind == "table":
        header, rows = _table_lines(block)
        if block.get("caption"):
            header = f"{block['caption']}\n{header}" if header else block["caption"]
        return _pack(rows, max_tokens, header) if rows else []
    if kind == "list":
        return _pack([f"- {item}" for item in block["items"] if item.strip()], max_tokens)
    text = block.get("text", "").strip()
    if not text:
        return []
    if count_tokens(text) <= max_tokens or kind == "code":
        return [text]
    return _pack(split_sentences(text), max_tokens)


def sentence_units(block: Block, max_tokens: int) -> list[str]:
    """The smallest pieces for sliding windows: sentences, list items, groups of table rows (with header)."""
    kind = block["type"]
    if kind == "paragraph":
        return split_sentences(block["text"])
    if kind == "list":
        return [f"- {item}" for item in block["items"] if item.strip()]
    return block_units(block, max_tokens)          # tables (by rows) and code stay as they are


# --------------------------------------------------------------------------- sections

@dataclass
class _Section:
    path: list[str]
    blocks: list[Block]


def sections_of(title: str, blocks: list[Block]) -> list[_Section]:
    """Blocks grouped under their heading path. A heading that repeats the title (some sites put it in an
    h2) is not added to the path."""
    stack: list[tuple[int, str]] = []
    sections = [_Section([title], [])]
    for block in blocks:
        if block["type"] == "heading":
            text = block["text"].strip()
            if not text or text.lower() == title.lower():
                continue
            level = block.get("level", 2)
            stack = [(lvl, t) for lvl, t in stack if lvl < level] + [(level, text)]
            sections.append(_Section([title] + [t for _, t in stack], []))
        else:
            sections[-1].blocks.append(block)
    return [s for s in sections if s.blocks]


def _windows(units: list[str], scheme: Scheme) -> list[str]:
    """Sliding windows over whole units: up to max_tokens, the next one starting overlap_tokens back."""
    out, start = [], 0
    sizes = [len(u.split()) for u in units]
    while start < len(units):
        end, size = start, 0
        while end < len(units) and (end == start or _fits(size + sizes[end], scheme.max_tokens)):
            size += sizes[end]
            end += 1
        out.append("\n".join(units[start:end]))
        if end >= len(units):
            break
        back, kept = end, 0                 # step back over whole units to repeat ~overlap_tokens
        while back - 1 > start and _fits(kept + sizes[back - 1], scheme.overlap_tokens):
            back -= 1
            kept += sizes[back]
        start = back
    return out


def _section_texts(section: _Section, scheme: Scheme) -> list[str]:
    if scheme.windows:
        units = [u for b in section.blocks for u in sentence_units(b, scheme.max_tokens)]
        return _windows(units, scheme)
    units = [u for b in section.blocks for u in block_units(b, scheme.max_tokens)]
    return _pack(units, scheme.max_tokens)


def _common_prefix(a: list[str], b: list[str]) -> list[str]:
    out = []
    for x, y in zip(a, b, strict=False):
        if x != y:
            break
        out.append(x)
    return out or a[:1]


def _labelled(path: list[str], text: str, common: list[str]) -> str:
    """The text, introduced by the headings that the merged chunk's path no longer shows."""
    extra = path[len(common):]
    return f"{' > '.join(extra)}:\n{text}" if extra else text


def _merge_small(parts: list[tuple[list[str], str]], scheme: Scheme) -> list[tuple[list[str], str]]:
    """sections scheme: consecutive parts under min_tokens are joined while the result still fits, so a
    one-line section does not become a chunk of its own. A large section is never merged, so it keeps its
    full heading path. The merged chunk keeps the path both share; each side keeps its heading as a line."""
    out: list[tuple[list[str], str]] = []
    carry: tuple[list[str], str] | None = None
    for path, text in parts:
        if carry is not None:
            cpath, ctext = carry
            common = _common_prefix(cpath, path)
            joined = _labelled(cpath, ctext, common) + "\n\n" + _labelled(path, text, common)
            if count_tokens(text) < scheme.min_tokens and count_tokens(joined) <= scheme.max_tokens:
                path, text = common, joined
            else:
                out.append(carry)
            carry = None
        if count_tokens(text) < scheme.min_tokens:
            carry = (path, text)
        else:
            out.append((path, text))
    if carry is not None:
        out.append(carry)
    return out


# --------------------------------------------------------------------------- fields

def facts_text(fields: dict) -> str | None:
    lines = []
    for key, label in FACT_FIELDS:
        value = fields.get(key)
        if value in (None, "", []):
            continue
        if isinstance(value, list):
            value = ", ".join(str(v) for v in value)
        lines.append(f"{label}: {value}")
    return "\n".join(lines) or None


def recipe_parts(title: str, recipes: list[dict], scheme: Scheme) -> list[tuple[list[str], str, str | None]]:
    """RecipeRadar: one part per recipe, from the selector fields."""
    out = []
    for recipe in recipes:
        name = (recipe.get("title") or "").strip()
        if not name:
            continue
        head = [f"Recipe: {name}"]
        if recipe.get("author"):
            head.append(f"By: {recipe['author']}")
        if recipe.get("calories"):
            head.append(f"Calories: {recipe['calories']}")
        quantities = recipe.get("quantities") or []
        lines = [f"- {q} {i}".strip() if q else f"- {i}"
                 for q, i in zip(quantities + [""] * len(recipe.get("ingredients") or []),
                                 recipe.get("ingredients") or [], strict=False)]
        header = "\n".join(head + (["Ingredients:"] if lines else []))
        for text in (_pack(lines, scheme.max_tokens, header) if lines else [header]):
            out.append(([title, name], text, recipe.get("source_url")))
    return out


# --------------------------------------------------------------------------- entry point

def clean_title(title: str) -> str:
    return _NAMESPACE.sub("", (title or "").strip()).strip() or "Untitled"


def chunk_document(title: str, blocks: list[Block], fields: dict | None = None,
                   scheme: str | Scheme = "sections") -> list[Chunk]:
    s = SCHEMES[scheme] if isinstance(scheme, str) else scheme
    fields = fields or {}
    title = clean_title(title)
    parts: list[tuple[list[str], str, str | None]] = []

    recipes = fields.get("recipes")
    if isinstance(recipes, list) and recipes and isinstance(recipes[0], dict):
        parts = recipe_parts(title, recipes, s)
    else:
        facts = facts_text(fields)
        if facts:
            parts.append(([title, FACTS_HEADING], facts, None))
        section_parts = [(sec.path, text) for sec in sections_of(title, blocks)
                         for text in _section_texts(sec, s)]
        if s.min_tokens:
            section_parts = _merge_small(section_parts, s)
        parts += [(path, text, None) for path, text in section_parts]

    return [Chunk(i, path, text, count_tokens(text), url) for i, (path, text, url) in enumerate(parts)]
