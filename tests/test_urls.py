"""URL normalization: equivalent URLs must collapse to one canonical string."""

import pytest

from scraper.urls import host_of, is_allowed_domain, normalize_url, url_hash


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # scheme and host are case-insensitive
        ("HTTPS://EN.Wikibooks.ORG/wiki/Cookbook:Hummus", "https://en.wikibooks.org/wiki/Cookbook:Hummus"),
        # the path is case-sensitive and must be kept
        ("https://foodhero.org/recipes/Atole", "https://foodhero.org/recipes/Atole"),
        # default ports are dropped, other ports kept
        ("https://foodhero.org:443/recipes/atole", "https://foodhero.org/recipes/atole"),
        ("http://testserver:80/a", "http://testserver/a"),
        ("http://testserver:8080/a", "http://testserver:8080/a"),
        # fragment removed
        ("https://en.wikibooks.org/wiki/Cookbook:Hummus#Recipes", "https://en.wikibooks.org/wiki/Cookbook:Hummus"),
        # empty path becomes "/"
        ("https://www.themealdb.com", "https://www.themealdb.com/"),
        # dot segments resolved
        ("https://foodhero.org/recipes/../recipes/./atole", "https://foodhero.org/recipes/atole"),
        # query parameters sorted, tracking parameters dropped
        ("https://foodhero.org/r?page=2&sort=az", "https://foodhero.org/r?page=2&sort=az"),
        ("https://foodhero.org/r?sort=az&page=2", "https://foodhero.org/r?page=2&sort=az"),
        ("https://foodhero.org/r?page=2&utm_source=mail&fbclid=abc", "https://foodhero.org/r?page=2"),
        # percent-encoding: unreserved decoded, the rest upper-cased, spaces encoded
        ("https://example.com/%7Euser/a%2fb", "https://example.com/~user/a%2Fb"),
        ("https://example.com/my recipe", "https://example.com/my%20recipe"),
        # trailing dot in the host
        ("https://example.com./a", "https://example.com/a"),
    ],
)
def test_normalize(raw, expected):
    assert normalize_url(raw) == expected


def test_relative_links_resolved_against_page():
    base = "https://en.wikibooks.org/wiki/Category:Recipes"
    assert normalize_url("/wiki/Cookbook:Hummus", base) == "https://en.wikibooks.org/wiki/Cookbook:Hummus"
    assert normalize_url("./Cookbook:Falafel", base) == "https://en.wikibooks.org/wiki/Cookbook:Falafel"
    # Without "./" the part before ":" is read as a URL scheme ("cookbook:"), so it is not crawlable.
    # This is why MediaWiki writes relative links to "Name:Page" titles as "./Name:Page".
    assert normalize_url("Cookbook:Falafel", base) is None
    assert normalize_url("?page=3", "https://foodhero.org/recipes?page=2") == "https://foodhero.org/recipes?page=3"


@pytest.mark.parametrize(
    "raw",
    ["mailto:chef@example.com", "javascript:void(0)", "tel:+123", "#top", "ftp://example.com/a", "", "   ",
     None, "http://example.com:notaport/", "https:///nohost"],
)
def test_not_crawlable_returns_none(raw):
    assert normalize_url(raw) is None


def test_equivalent_urls_share_hash():
    a = normalize_url("HTTPS://foodhero.org:443/recipes/atole?utm_campaign=x#Ingredients")
    b = normalize_url("https://foodhero.org/recipes/atole")
    assert a == b
    assert url_hash(a) == url_hash(b)
    assert len(url_hash(a)) == 40


def test_normalization_is_idempotent():
    url = "HTTPS://Example.com:443/a/../b/%7Ex?z=1&a=2#f"
    once = normalize_url(url)
    assert normalize_url(once) == once


def test_domain_scope():
    assert host_of("https://EN.wikibooks.org/wiki/x") == "en.wikibooks.org"
    assert is_allowed_domain("https://en.wikibooks.org/wiki/x", ["en.wikibooks.org"])
    assert is_allowed_domain("https://www.foodhero.org/x", ["foodhero.org"])         # subdomain
    assert not is_allowed_domain("https://en.wikipedia.org/wiki/x", ["en.wikibooks.org"])
    assert not is_allowed_domain("https://evilfoodhero.org/x", ["foodhero.org"])     # not a subdomain


def test_keep_fragment_for_single_page_apps():
    url = "https://www.reciperadar.com/#search&action=search&include=chickpea&page=2"
    assert normalize_url(url) == "https://www.reciperadar.com/"                   # default: fragment dropped
    assert normalize_url(url, keep_fragment=True) == url                         # SPA routing kept
    # an in-page anchor alone is still not a new page
    assert normalize_url("#top") is None
    assert normalize_url("#search&page=3", "https://www.reciperadar.com/", keep_fragment=True) == (
        "https://www.reciperadar.com/#search&page=3"
    )


def test_drop_site_specific_params():
    url = "https://eatfresh.org/find-a-recipe/page/2/?tab=recipes"
    assert normalize_url(url) == url
    assert normalize_url(url, drop_params=["tab"]) == "https://eatfresh.org/find-a-recipe/page/2/"
