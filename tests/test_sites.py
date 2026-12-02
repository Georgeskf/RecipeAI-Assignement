"""Site configuration (config/sites.yaml) and link extraction, checked against saved pages."""

import pytest

from scraper.links import extract_links
from scraper.sites import SiteConfigError, expand_template, load_sites


def test_three_sites_with_the_required_kinds(sites):
    assert {s.kind for s in sites.values()} >= {"static", "javascript", "paginated"}
    assert sites["wikibooks"].renderer == "http"
    assert sites["eatfresh"].renderer == "http"
    assert sites["reciperadar"].renderer == "browser"   # only the JavaScript site uses a browser


def test_seed_templates_generate_result_pages(sites):
    seeds = sites["reciperadar"].all_seeds()
    assert len(seeds) == 6 * 20
    assert seeds[0] == "https://www.reciperadar.com/#search&action=search&include=chickpea&page=1"
    assert len(set(seeds)) == len(seeds)


def test_expand_template():
    assert expand_template("/{a}/{n}", {"a": ["x", "y"], "n": "1-2"}) == ["/x/1", "/x/2", "/y/1", "/y/2"]


def test_wikibooks_rules(sites, fixture_text):
    wb = sites["wikibooks"]
    links = extract_links(fixture_text("wikibooks_category_recipes.html"),
                          "https://en.wikibooks.org/wiki/Category:Recipes", wb.normalize)
    in_scope = [link.url for link in links if wb.in_scope(link.url)]
    assert "https://en.wikibooks.org/wiki/Cookbook:1-2-3-4_Cake" in in_scope
    assert "https://en.wikibooks.org/wiki/Category:Recipes_by_ingredient" in in_scope
    assert len([u for u in in_scope if wb.is_document(u)]) > 150
    # not followed: navigation pages, other namespaces, other wikis, /w/ (disallowed by robots.txt)
    assert not wb.in_scope("https://en.wikibooks.org/wiki/Cookbook:Table_of_Contents")
    assert not wb.in_scope("https://en.wikibooks.org/wiki/Cookbook:Requested_Recipes")
    assert not wb.in_scope("https://en.wikibooks.org/wiki/Special:Random")
    assert not wb.in_scope("https://en.wikipedia.org/wiki/Hummus")
    assert not wb.in_scope("https://en.wikibooks.org/w/index.php?title=Category:Recipes&pagefrom=B")
    assert not wb.is_document("https://en.wikibooks.org/wiki/Category:Recipes")   # categories only give links


def test_eatfresh_pagination_and_recipes(sites, fixture_text):
    ef = sites["eatfresh"]
    links = extract_links(fixture_text("eatfresh_listing_page2.html"),
                          "https://eatfresh.org/find-a-recipe/page/2/", ef.normalize)
    in_scope = [link.url for link in links if ef.in_scope(link.url)]
    recipes = [u for u in in_scope if ef.is_document(u)]
    pages = [u for u in in_scope if ef.is_depth_neutral(u)]
    assert len(recipes) == 12                                           # 12 recipes per listing page
    assert "https://eatfresh.org/find-a-recipe/page/3/" in pages      # "?tab=recipes" dropped
    assert all("?" not in u for u in in_scope)
    # pagination does not increase depth, a recipe is one level deeper
    assert ef.child_depth(0, "https://eatfresh.org/find-a-recipe/page/48/") == 0
    assert ef.child_depth(0, recipes[0]) == 1
    assert ef.max_depth == 1


def test_link_text_is_kept(sites, fixture_text):
    wb = sites["wikibooks"]
    links = extract_links(fixture_text("wikibooks_category_recipes.html"),
                          "https://en.wikibooks.org/wiki/Category:Recipes", wb.normalize)
    cake = next(link for link in links if link.url.endswith("/Cookbook:1-2-3-4_Cake"))
    assert cake.text == "Cookbook:1-2-3-4 Cake"


def test_link_text_fallbacks():
    html = """<a href="/a"><img src="x.jpg" alt="Lentil soup photo"></a>
              <a href="/b" title="Bean stew"></a>
              <div class="card"><h3>Pumpkin muffins</h3><a class="stretched-link" href="/c"></a></div>
              <a href="/d"></a><a href="/d">Late text</a>"""
    texts = {link.url.rsplit("/", 1)[1]: link.text for link in extract_links(html, "https://x.org/")}
    assert texts == {"a": "Lentil soup photo", "b": "Bean stew", "c": "Pumpkin muffins", "d": "Late text"}


def test_links_are_unique_and_absolute(fixture_text):
    links = extract_links(fixture_text("wikibooks_hummus.html"), "https://en.wikibooks.org/wiki/Cookbook:Hummus")
    urls = [link.url for link in links]
    assert len(urls) == len(set(urls))
    assert all(u.startswith(("http://", "https://")) for u in urls)


def test_invalid_config_is_rejected(tmp_path):
    bad = tmp_path / "sites.yaml"
    bad.write_text("sites:\n  x:\n    name: X\n    allowed_domains: [x.org]\n    seeds: [https://x.org/]\n"
                   "    renderer: telepathy\n")
    with pytest.raises(SiteConfigError, match="renderer"):
        load_sites(bad)
    bad.write_text("sites:\n  x:\n    name: X\n    allowed_domains: [x.org]\n    seeds: [https://x.org/]\n"
                   "    follow_patterns: ['(unclosed']\n")
    with pytest.raises(SiteConfigError, match="invalid regex"):
        load_sites(bad)


def test_title_template_for_single_page_apps(sites):
    rr = sites["reciperadar"]
    url = "https://www.reciperadar.com/#search&action=search&include=chickpea&page=2"
    assert rr.title_for(url, "RecipeRadar - search recipes") == "RecipeRadar: recipes with chickpea, page 2"
    assert rr.title_for("https://www.reciperadar.com/", "Fallback") == "Fallback"     # parameters missing
    assert sites["eatfresh"].title_for("https://eatfresh.org/x/", "Cilantro Pesto") == "Cilantro Pesto"
