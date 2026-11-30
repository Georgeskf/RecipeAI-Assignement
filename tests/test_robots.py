"""robots.txt checks against the real robots.txt files of the sites, saved in tests/fixtures/."""

import pytest

from scraper.robots import (
    ALLOW_ALL,
    CACHE_TTL_OK,
    CACHE_TTL_UNREACHABLE,
    DISALLOW_ALL,
    RobotsPolicy,
    robots_url_for,
    rules_from_response,
)


@pytest.fixture
def wikibooks(fixture_text, user_agent):
    return RobotsPolicy(fixture_text("robots_wikibooks.txt"), user_agent)


@pytest.fixture
def foodhero(fixture_text, user_agent):
    return RobotsPolicy(fixture_text("robots_foodhero.txt"), user_agent)


def test_robots_url_is_at_host_root():
    assert robots_url_for("https://en.wikibooks.org/wiki/Cookbook:Hummus") == "https://en.wikibooks.org/robots.txt"
    assert robots_url_for("http://testserver:8080/sim/recipes?page=2") == "http://testserver:8080/robots.txt"


def test_wikibooks_allows_recipe_pages(wikibooks):
    assert wikibooks.allowed("https://en.wikibooks.org/wiki/Cookbook:Hummus")
    assert wikibooks.allowed("https://en.wikibooks.org/wiki/Category:Recipes")


@pytest.mark.parametrize(
    "url",
    [
        "https://en.wikibooks.org/w/index.php?title=Cookbook:Hummus&action=edit",  # Disallow: /w/
        "https://en.wikibooks.org/wiki/Special:Random",                            # Disallow: /wiki/Special:
        "https://en.wikibooks.org/wiki/Special%3ARandom",                          # same, percent-encoded
    ],
)
def test_wikibooks_blocks_dynamic_pages(wikibooks, url):
    assert not wikibooks.allowed(url)


def test_rules_for_other_agents_do_not_apply_to_us(fixture_text, user_agent, wikibooks):
    text = fixture_text("robots_wikibooks.txt")
    hummus = "https://en.wikibooks.org/wiki/Cookbook:Hummus"
    assert not RobotsPolicy(text, "MJ12bot").allowed(hummus)          # MJ12bot is banned completely
    assert RobotsPolicy(text, "SemrushBot").crawl_delay() == 5.0       # Crawl-delay only for SemrushBot
    assert wikibooks.crawl_delay() is None                             # ...not for us


def test_foodhero_wildcards_and_end_anchor(foodhero):
    assert foodhero.allowed("https://foodhero.org/recipes/atole")
    assert not foodhero.allowed("https://foodhero.org/search/chili")
    assert not foodhero.allowed("https://foodhero.org/admin/")
    # "Disallow: /core/" but "Allow: /core/*.css$": the longer, more specific rule wins
    assert foodhero.allowed("https://foodhero.org/core/themes/style.css")
    assert not foodhero.allowed("https://foodhero.org/core/install.php")


def test_themealdb_allows_everything(fixture_text, user_agent):
    policy = RobotsPolicy(fixture_text("robots_themealdb.txt"), user_agent)
    assert policy.allowed("https://www.themealdb.com/meal/52772")


def test_crawl_delay_for_our_agent(user_agent):
    policy = RobotsPolicy("User-agent: RecipeAIBot\nCrawl-delay: 2\nDisallow: /private/\n", user_agent)
    assert policy.crawl_delay() == 2.0
    assert not policy.allowed("https://example.com/private/x")
    assert policy.allowed("https://example.com/recipes")


@pytest.mark.parametrize(
    ("status", "expected_text", "expected_ttl"),
    [
        (200, "User-agent: *\nDisallow: /x\n", CACHE_TTL_OK),   # file is used
        (404, ALLOW_ALL, CACHE_TTL_OK),                          # no robots.txt -> everything allowed
        (403, ALLOW_ALL, CACHE_TTL_OK),                          # any 4xx counts as "unavailable"
        (503, DISALLOW_ALL, CACHE_TTL_UNREACHABLE),              # server error -> assume disallowed
        (None, DISALLOW_ALL, CACHE_TTL_UNREACHABLE),             # network error / timeout -> same
    ],
)
def test_rfc9309_status_handling(status, expected_text, expected_ttl):
    assert rules_from_response(status, "User-agent: *\nDisallow: /x\n") == (expected_text, expected_ttl)


def test_unreachable_robots_blocks_and_missing_robots_allows(user_agent):
    url = "https://example.com/recipes/1"
    assert not RobotsPolicy.from_response(503, None, user_agent).allowed(url)
    assert not RobotsPolicy.from_response(None, None, user_agent).allowed(url)
    assert RobotsPolicy.from_response(404, "<html>Not found</html>", user_agent).allowed(url)
    assert RobotsPolicy.from_response(200, "", user_agent).allowed(url)   # empty file = no rules
