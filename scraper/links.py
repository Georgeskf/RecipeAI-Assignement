"""Link extraction: every <a href> on a page, with its text, as absolute normalized URLs.

Used twice: the crawler follows the links that are in scope (Task 2), and every link is
stored with its source page and text (Task 4: "which pages link to which").
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from bs4 import BeautifulSoup

from .cleaning import collapse
from .urls import normalize_url


@dataclass(frozen=True)
class Link:
    url: str    # absolute, normalized target
    text: str   # visible link text (or the title/aria-label attribute when the link has no text)


def extract_links(
    html: str,
    base_url: str,
    normalize: Callable[[str, str], str | None] | None = None,
) -> list[Link]:
    """Return the page's links in document order, one per target URL.

    `normalize(href, base)` lets a site apply its own options (see SiteConfig.normalize);
    by default the generic normalize_url is used. A <base href> in the page is respected.
    """
    soup = BeautifulSoup(html, "lxml")
    base_tag = soup.find("base", href=True)
    base = normalize_url(base_tag["href"], base_url) if base_tag else base_url
    norm = normalize or (lambda href, b: normalize_url(href, b))

    seen: dict[str, Link] = {}
    for a in soup.find_all("a", href=True):
        url = norm(a["href"], base or base_url)
        if not url:
            continue
        text = _link_text(a)
        if url not in seen or (not seen[url].text and text):   # a later link may carry the text
            seen[url] = Link(url=url, text=text)
    return list(seen.values())


def _link_text(a) -> str:
    """Visible text; for an image link, the image's alt text; else the title / aria-label attribute."""
    text = collapse(a.get_text(" "))
    if not text:
        img = a.find("img", alt=True)
        text = collapse(img["alt"]) if img else ""
    text = text or a.get("title", "") or a.get("aria-label", "")
    if not text:
        # an empty link stretched over a card (common in Bootstrap): use the card's heading
        for parent in list(a.parents)[:3]:
            if len(parent.find_all("a", href=True)) > 1:   # no longer a single card: stop
                break
            heading = parent.find(["h1", "h2", "h3", "h4", "h5", "h6"])
            if heading and collapse(heading.get_text(" ")):
                text = collapse(heading.get_text(" "))
                break
    return text[:500]
