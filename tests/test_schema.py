"""Document schema: valid documents pass, invalid ones are rejected with a readable reason."""

from datetime import UTC, datetime

import pytest

from scraper.cleaning import CleanedPage, clean_html, content_hash
from scraper.schema import validate_document


def doc_values(page: CleanedPage, **overrides):
    values = {"url": "https://eatfresh.org/recipe/x/y/", "site_id": "eatfresh", "title": page.title,
              "blocks": page.blocks, "content_hash": content_hash(page), "crawled_at": datetime.now(UTC),
              "version": 1, "fields": {"servings": 8}}
    values.update(overrides)
    return values


@pytest.fixture
def page(fixture_text):
    return clean_html(fixture_text("boilerplate_page.html"))


def test_real_cleaned_pages_are_valid(fixture_text):
    for name in ["wikibooks_recipe_cake.html", "eatfresh_cilantro_pesto.html", "foodhero_atole.html"]:
        p = clean_html(fixture_text(name))
        doc, reason = validate_document(**doc_values(p))
        assert doc is not None, (name, reason)
    assert {b.type for b in doc.blocks} >= {"heading", "paragraph", "list"}


@pytest.mark.parametrize(("change", "expected_reason"), [
    ({"title": ""}, "title"),
    ({"blocks": []}, "blocks"),
    ({"url": "ftp://example.com/x"}, "url"),
    ({"version": 0}, "version"),
    ({"content_hash": "not-a-hash"}, "content_hash"),
    ({"crawled_at": "yesterday"}, "crawled_at"),
    ({"surprise": 1}, "surprise"),                                   # unknown fields are refused
])
def test_invalid_documents_are_rejected(page, change, expected_reason):
    doc, reason = validate_document(**doc_values(page, **change))
    assert doc is None
    assert expected_reason in reason


@pytest.mark.parametrize(("block", "expected_reason"), [
    ({"type": "heading", "level": 9, "text": "Too deep"}, "level"),
    ({"type": "list", "ordered": False, "items": []}, "items"),
    ({"type": "table", "header": None, "rows": []}, "header or one row"),
    ({"type": "video", "text": "?"}, "type"),
])
def test_invalid_blocks_are_rejected(block, expected_reason):
    p = CleanedPage("A title", [block])
    doc, reason = validate_document(**doc_values(p))
    assert doc is None and expected_reason in reason


def test_hash_must_match_the_content(page):
    other = CleanedPage("Another title", page.blocks)
    doc, reason = validate_document(**doc_values(page, content_hash=content_hash(other)))
    assert doc is None and "does not match" in reason
