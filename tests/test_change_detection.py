"""Change detection: only real content edits create a new version.

The "re-crawled" pages are made from the saved Wikibooks page by changing either boilerplate
(which must NOT count as a change) or the recipe content (which must).
"""

import pytest

from scraper.change import ChangeKind, conditional_headers, detect_change
from scraper.cleaning import clean_html, content_hash

WIKIBOOKS = dict(
    content_selector="#mw-content-text .mw-parser-output",
    title_selector="#firstHeading",
    remove_selectors=[".mw-editsection", ".navbox", ".catlinks", "#toc", ".toc", ".noprint",
                      ".mw-references-wrap", "sup.reference", ".mw-empty-elt"],
)
SENTENCE = "Hummus may be used either as a dip or a spread."


def hash_of(html: str) -> str:
    return content_hash(clean_html(html, **WIKIBOOKS))


@pytest.fixture
def original(fixture_text) -> str:
    return fixture_text("wikibooks_hummus.html")


def test_same_page_same_hash(original):
    assert hash_of(original) == hash_of(original)
    assert len(hash_of(original)) == 64   # SHA-256 hex


@pytest.mark.parametrize(
    ("old", "new"),
    [
        # footer timestamp changes on every edit of the wiki, even of other sections' templates
        ("This page was last edited on 22 November 2024, at 01:53.",
         "This page was last edited on 30 November 2026, at 10:00."),
        # per-request ID inside an inline script
        ('wgRequestId":"0d6d2258-3ae7-4a07-bc31-2e3b18dd20c7"', 'wgRequestId":"ffffffff-0000-0000-0000-000000000000"'),
        # navigation menu changed
        ('<li id="n-mainpage" class="mw-list-item">', '<li id="n-mainpage" class="mw-list-item"><a>New menu entry</a>'),
        # an ad and a script injected into the article
        (SENTENCE, SENTENCE + '<div class="ad-banner">Buy now!</div><script>track()</script>'),
        # only HTML formatting (whitespace) changed
        (SENTENCE, SENTENCE.replace(" ", "\n   ")),
    ],
)
def test_boilerplate_changes_do_not_change_hash(original, old, new):
    assert old in original
    assert hash_of(original.replace(old, new, 1)) == hash_of(original)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (SENTENCE, "Hummus may be used as a dip, a spread or a sauce."),                  # text edited
        ("<h2", "<h3"),                                                                 # heading level changed
        ("Condiments</a></td>", "Dips</a></td>"),                                         # table cell edited
        ("Use a high-powered blender", "Use a strong blender"),                           # list item edited
    ],
)
def test_content_changes_change_hash(original, old, new):
    assert old in original
    assert hash_of(original.replace(old, new, 1)) != hash_of(original)


def test_detect_change_on_recrawl(original):
    first = hash_of(original)
    edited = hash_of(original.replace(SENTENCE, "Hummus is great on toast."))

    assert detect_change(200, first, None) is ChangeKind.NEW             # first crawl
    assert detect_change(200, first, first) is ChangeKind.UNCHANGED      # re-crawl, nothing changed
    assert detect_change(200, edited, first) is ChangeKind.CHANGED       # re-crawl, edited -> new version
    assert detect_change(304, None, first) is ChangeKind.NOT_MODIFIED    # server says "not modified"
    assert detect_change(404, None, first) is ChangeKind.REMOVED         # page disappeared
    assert detect_change(410, None, first) is ChangeKind.REMOVED
    assert detect_change(404, None, None) is ChangeKind.NOT_FOUND        # never had it


@pytest.mark.parametrize("status", [429, 500, 503])
def test_errors_are_not_changes(status):
    with pytest.raises(ValueError):
        detect_change(status, None, "abc")


def test_304_needs_a_stored_version():
    with pytest.raises(ValueError):
        detect_change(304, None, None)


def test_conditional_headers():
    assert conditional_headers('"abc123"', "Sat, 22 Nov 2026 10:00:00 GMT") == {
        "If-None-Match": '"abc123"',
        "If-Modified-Since": "Sat, 22 Nov 2026 10:00:00 GMT",
    }
    assert conditional_headers('W/"x"', None) == {"If-None-Match": 'W/"x"'}
    assert conditional_headers(None, None) == {}   # site without validators -> plain GET, compare hashes
