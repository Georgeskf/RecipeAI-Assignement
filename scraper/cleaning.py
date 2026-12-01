"""HTML cleaning: turn a page into an ordered list of structured content blocks.

The structure is kept on purpose (Phase 2 reuses it): instead of one blob of text, a page becomes

    [{"type": "heading", "level": 2, "text": "Ingredients"},
     {"type": "list", "ordered": False, "items": ["1 can chickpeas", "2 tbsp tahini"]},
     {"type": "paragraph", "text": "Blend until smooth."},
     {"type": "table", "header": ["Nutrient", "Amount"], "rows": [["Calories", "120"]]}]

Parsing uses BeautifulSoup with the lxml parser, never regular expressions on HTML.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

Block = dict[str, Any]

# Elements that are never content.
REMOVE_TAGS = [
    "script", "style", "noscript", "template", "iframe", "object", "embed", "svg", "canvas",
    "form", "button", "input", "select", "textarea", "nav", "footer", "aside", "link", "meta",
]
# ARIA landmark roles that mark site chrome rather than the page's own content.
REMOVE_ROLES = {"navigation", "banner", "contentinfo", "complementary", "search", "dialog", "alert"}
# class / id words that mark ads and other boilerplate (matched as whole words: "ad" but not "head").
BOILERPLATE_WORDS = re.compile(
    r"(?:^|[\s_-])(ad|ads|advert|advertisement|adsbygoogle|sponsor|sponsored|promo|cookie|cookies|"
    r"consent|newsletter|share|sharing|social|breadcrumb|breadcrumbs|related|comments?|popup|modal|"
    r"skip-link|visually-hidden|sr-only)(?:$|[\s_-])",
    re.IGNORECASE,
)

HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
# Block-level elements: their text is separated from neighbouring text by a space
# ("<td>a</td><td>b</td>" -> "a b"), while inline text is joined exactly ("<b>sugar</b>," -> "sugar,").
BLOCK_LEVEL = [
    "address", "article", "blockquote", "dd", "div", "dl", "dt", "figcaption", "figure", "h1", "h2", "h3",
    "h4", "h5", "h6", "header", "li", "main", "ol", "p", "pre", "section", "table", "td", "th", "tr", "ul",
]
# Inline elements: their text belongs to the surrounding paragraph.
INLINE = {
    "a", "abbr", "b", "bdi", "bdo", "cite", "code", "data", "dfn", "em", "font", "i", "kbd", "mark",
    "q", "s", "samp", "small", "span", "strong", "sub", "sup", "time", "u", "var", "wbr", "br", "img",
    "label", "del", "ins",
}


@dataclass
class CleanedPage:
    title: str
    blocks: list[Block] = field(default_factory=list)

    def text(self) -> str:
        """Plain text of all blocks (for full-text search later)."""
        return "\n".join(block_text(b) for b in self.blocks)


# <br> is replaced by this marker before text is read. It is not whitespace, so collapse() keeps it
# and turns it into "\n": "1 cup water<br>2 tbsp tahini" stays two lines, while newlines that are
# only HTML source formatting are collapsed into spaces like a browser does.
_LINE_BREAK = "\ue000"


def collapse(text: str) -> str:
    """Collapse whitespace (newlines, tabs, nbsp) into single spaces; <br> becomes a real line break."""
    lines = (" ".join(part.split()) for part in text.split(_LINE_BREAK))
    return "\n".join(line for line in lines if line)


def block_text(block: Block) -> str:
    if block["type"] == "list":
        return "\n".join(block["items"])
    if block["type"] == "table":
        rows = ([block["header"]] if block.get("header") else []) + block["rows"]
        return "\n".join(" | ".join(r) for r in rows)
    return block["text"]


# --------------------------------------------------------------------------- boilerplate removal

def _is_boilerplate(tag: Tag) -> bool:
    attrs = tag.attrs or {}
    if attrs.get("role") in REMOVE_ROLES:
        return True
    if "hidden" in attrs or attrs.get("aria-hidden") == "true":
        return True
    style = attrs.get("style", "").replace(" ", "").lower()
    if "display:none" in style or "visibility:hidden" in style:
        return True
    words = " ".join(attrs.get("class", [])) + " " + str(attrs.get("id", ""))
    return bool(BOILERPLATE_WORDS.search(words))


def remove_boilerplate(soup: BeautifulSoup | Tag, extra_selectors: list[str] | tuple[str, ...] = ()) -> None:
    for comment in soup.find_all(string=lambda s: isinstance(s, Comment)):
        comment.extract()
    for tag in soup.find_all(REMOVE_TAGS):
        tag.decompose()
    # A page-level <header> is site chrome; a <header> inside <article>/<main> often holds the recipe title.
    for tag in soup.find_all("header"):
        if not tag.find_parent(["article", "main"]):
            tag.decompose()
    for selector in extra_selectors:
        for tag in soup.select(selector):
            tag.decompose()
    for tag in soup.find_all(True):
        if tag.decomposed:  # already removed together with a parent
            continue
        if tag.name not in ("html", "body", "main", "article") and _is_boilerplate(tag):
            tag.decompose()


# --------------------------------------------------------------------------- block extraction

def _list_items(lst: Tag) -> list[str]:
    """Items of a <ul>/<ol>; nested lists are flattened right after their parent item."""
    items: list[str] = []
    for li in lst.find_all("li", recursive=False):
        nested = li.find_all(["ul", "ol"], recursive=False)
        for n in nested:
            n.extract()
        text = collapse(li.get_text())
        if text:
            items.append(text)
        for n in nested:
            items.extend(_list_items(n))
    return items


def _table(table: Tag) -> Block | None:
    rows: list[list[str]] = []
    header: list[str] | None = None
    for tr in table.find_all("tr"):
        if tr.find_parent("table") is not table:  # skip rows of nested tables
            continue
        cells = tr.find_all(["th", "td"], recursive=False)
        values = [collapse(c.get_text()) for c in cells]
        if not any(values):
            continue
        is_header = all(c.name == "th" for c in cells) or tr.find_parent("thead") is not None
        if header is None and not rows and is_header and len(cells) > 1:
            header = values
        else:
            rows.append(values)
    if not rows and not header:
        return None
    block: Block = {"type": "table", "header": header, "rows": rows}
    caption = table.find("caption")
    if caption and collapse(caption.get_text()):
        block["caption"] = collapse(caption.get_text())
    return block


# Elements that never appear inside a cell of a real data table, but do inside layout tables.
_LAYOUT_CELL_CONTENT = ["table", "div", "ul", "ol", "section", "article", "h1", "h2", "h3", "h4", "h5", "h6"]


def _is_layout_table(table: Tag) -> bool:
    """A table whose cells hold other tables, lists, headings or <div> blocks is layout, not data.

    Data tables (nutrition facts, infoboxes) keep text in their cells; layout tables (old-style
    page grids, card lists) put whole sections in them.
    """
    for cell in table.find_all(["td", "th"]):
        if cell.find(_LAYOUT_CELL_CONTENT):
            return True
    return False


class _BlockBuilder:
    def __init__(self) -> None:
        self.blocks: list[Block] = []
        self._inline: list[str] = []

    def flush(self) -> None:
        text = collapse(" ".join(self._inline))
        self._inline = []
        if text:
            self.blocks.append({"type": "paragraph", "text": text})

    def walk(self, element: Tag) -> None:
        for child in element.children:
            if isinstance(child, NavigableString):
                self._inline.append(str(child))
                continue
            if not isinstance(child, Tag):
                continue
            name = child.name
            if name in INLINE and not child.find(BLOCK_LEVEL):
                self._inline.append(child.get_text())
                continue
            # an inline element that wraps blocks (<span><h3>..</h3><div>..</div></span>) is a container
            self.flush()
            if name in HEADINGS:
                text = collapse(child.get_text())
                if text:
                    self.blocks.append({"type": "heading", "level": int(name[1]), "text": text})
            elif name == "p":
                text = collapse(child.get_text())
                if text:
                    self.blocks.append({"type": "paragraph", "text": text})
            elif name in ("ul", "ol"):
                items = _list_items(child)
                if items:
                    self.blocks.append({"type": "list", "ordered": name == "ol", "items": items})
            elif name == "dl":
                items = [collapse(x.get_text()) for x in child.find_all(["dt", "dd"])]
                items = [i for i in items if i]
                if items:
                    self.blocks.append({"type": "list", "ordered": False, "items": items})
            elif name == "table" and _is_layout_table(child):
                # A table used for page layout, not data: look inside its cells.
                self.walk(child)
                self.flush()
            elif name == "table":
                table = _table(child)
                if table:
                    self.blocks.append(table)
            elif name == "pre":
                text = child.get_text().strip("\n")
                if text.strip():
                    self.blocks.append({"type": "code", "text": text})
            else:  # div, section, article, figure, blockquote, ... -> look inside
                self.walk(child)
                self.flush()
        # text left at the end of this container is flushed by the caller


def _find_title(soup: BeautifulSoup, root: Tag, title_selector: str | None) -> str:
    candidates = []
    if title_selector:
        candidates.append(soup.select_one(title_selector))
    candidates += [root.find("h1"), soup.find("h1"), soup.find("title")]
    for c in candidates:
        if c is not None and collapse(c.get_text()):
            return collapse(c.get_text())
    return ""


def clean_html(
    html: str,
    content_selector: str | None = None,
    title_selector: str | None = None,
    remove_selectors: list[str] | tuple[str, ...] = (),
) -> CleanedPage:
    """Clean `html` into a title and ordered content blocks.

    content_selector: CSS selector of the main content (per site); if missing or not found,
                      <main>, <article>, [role=main] or <body> is used.
    title_selector:   CSS selector of the page title; falls back to the first <h1>, then <title>.
    remove_selectors: extra site-specific boilerplate to drop (edit links, share bars...).
    """
    soup = BeautifulSoup(html, "lxml")
    title = _find_title(soup, soup, title_selector)  # read before chrome (e.g. <header>) is removed
    remove_boilerplate(soup, remove_selectors)
    for br in soup.find_all("br"):
        br.replace_with(_LINE_BREAK)
    for tag in soup.find_all(BLOCK_LEVEL):
        tag.insert_before(" ")
        tag.insert_after(" ")

    root = soup.select_one(content_selector) if content_selector else None
    if root is None:
        root = (soup.find("main") or soup.find("article") or soup.find(attrs={"role": "main"})
                or soup.body or soup)

    builder = _BlockBuilder()
    builder.walk(root)
    builder.flush()
    return CleanedPage(title=title or _find_title(soup, root, None), blocks=builder.blocks)


def content_hash(page: CleanedPage) -> str:
    """SHA-256 of the cleaned content (title + blocks).

    Hashing the cleaned blocks instead of the raw HTML means that changes in ads, scripts,
    navigation or tracking IDs do not count as a content change; only real edits do.
    """
    canonical = json.dumps({"title": page.title, "blocks": page.blocks}, sort_keys=True,
                           ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
