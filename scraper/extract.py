"""Site-specific fields (ingredients, servings, calories, ...) extracted with selectors.

Each site lists its fields in config/sites.yaml under `fields:`. A field is one of:

    name: {selector: '.ingredients-item', many: true}          text of every match (list)
    name: {selector: 'a.title', attr: href}                    an attribute instead of the text
    name: {selector: '.recipe-info', pattern: 'Serves\\s*:\\s*(\\d+)', type: int}
                                                               first regex group, converted
    name: {kv_table: 'table.infobox', key: Servings}           a key/value table (infobox) -> one value
    name: {kv_table: 'table.infobox'}                          ... or the whole table as a dict
    name: {section: 'Ingredients'}                             list items under the heading that matches
    name: {selector: 'tr.recipe', many: true, fields: {...}}   one object per match, with its own fields

Conventional parsing only (BeautifulSoup + regular expressions on extracted *text*); no AI.
Missing fields are simply left out: a page without servings still becomes a document.
"""

from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup, Tag

from .cleaning import collapse

HEADINGS = ["h1", "h2", "h3", "h4", "h5", "h6"]


def _text(el: Tag) -> str:
    """Text with tags separated by spaces, then tidied: "Chickpeas , rinsed" -> "Chickpeas, rinsed",
    "1 ⁄ 2" -> "1⁄2"."""
    text = collapse(el.get_text(" "))
    text = re.sub(r"\s+([,.;:!?)%])", r"\1", text)
    text = re.sub(r"\(\s+", "(", text)
    return re.sub(r"\s*⁄\s*", "⁄", text)


def _convert(value: str, kind: str | None) -> Any:
    if kind == "int":
        m = re.search(r"\d+", value.replace(",", ""))
        return int(m.group()) if m else None
    if kind == "float":
        m = re.search(r"\d+(?:\.\d+)?", value.replace(",", ""))
        return float(m.group()) if m else None
    return value


def _apply_pattern(value: str, pattern: str | None) -> str | None:
    if not pattern:
        return value
    m = re.search(pattern, value, re.IGNORECASE)
    if not m:
        return None
    return collapse(m.group(1) if m.groups() else m.group(0))


def _single_value(el: Tag, spec: dict) -> Any:
    raw = el.get(spec["attr"], "") if spec.get("attr") else _text(el)
    if isinstance(raw, list):
        raw = " ".join(raw)
    value = _apply_pattern(raw, spec.get("pattern"))
    if value in (None, ""):
        return None
    return _convert(value, spec.get("type"))


def _kv_table(root: Tag, spec: dict) -> Any:
    table = root.select_one(spec["kv_table"])
    if table is None:
        return None
    pairs = {}
    for tr in table.find_all("tr"):
        cells = tr.find_all(["th", "td"], recursive=False)
        if len(cells) == 2:
            key, value = _text(cells[0]), _text(cells[1])
            if key and value:
                pairs[key] = value
    if "key" in spec:
        value = pairs.get(spec["key"])
        return _convert(value, spec.get("type")) if value else None
    return pairs or None


def _section_items(root: Tag, spec: dict) -> list[str] | None:
    """List items after the heading matching spec['section'], up to the next heading of the same level."""
    pattern = re.compile(spec["section"], re.IGNORECASE)
    heading = next((h for h in root.find_all(HEADINGS) if pattern.search(_text(h))), None)
    if heading is None:
        return None
    level = int(heading.name[1])
    # MediaWiki wraps headings in <div class="mw-heading">; walk from the wrapper if there is one
    wrapped = heading.parent is not None and "mw-heading" in (heading.parent.get("class") or [])
    start = heading.parent if wrapped else heading
    items: list[str] = []
    for el in start.find_all_next():
        if start in el.parents:              # the heading's own wrapper contents
            continue
        if el.name in HEADINGS and int(el.name[1]) <= level:
            break
        if el.name == "li" and not el.find_parent(["nav", "table"]):
            text = _text(el)
            if text:
                items.append(text)
    return items or None


def extract_fields(root: Tag | BeautifulSoup, specs: dict[str, dict]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, spec in (specs or {}).items():
        if "kv_table" in spec:
            value = _kv_table(root, spec)
        elif "section" in spec:
            value = _section_items(root, spec)
        elif spec.get("many"):
            matches = root.select(spec["selector"])
            if spec.get("fields"):
                value = [extract_fields(m, spec["fields"]) for m in matches] or None
            else:
                value = [v for v in (_single_value(m, spec) for m in matches) if v not in (None, "")] or None
        else:
            el = root.select_one(spec["selector"])
            value = _single_value(el, spec) if el is not None else None
        if value not in (None, [], {}):
            out[name] = value
    return out


def extract_from_html(html: str, specs: dict[str, dict]) -> dict[str, Any]:
    if not specs:
        return {}
    return extract_fields(BeautifulSoup(html, "lxml"), specs)
