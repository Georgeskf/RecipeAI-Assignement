"""HTML cleaning on saved pages: boilerplate removed, structure kept as ordered blocks."""

import pytest

from scraper.cleaning import CleanedPage, clean_html, collapse

# Site-specific settings (they move to the site configuration in Task 2)
WIKIBOOKS = dict(
    content_selector="#mw-content-text .mw-parser-output",
    title_selector="#firstHeading",
    remove_selectors=[".mw-editsection", ".navbox", ".catlinks", "#toc", ".toc", ".noprint",
                      ".mw-references-wrap", "sup.reference", ".mw-empty-elt"],
)
FOODHERO = dict(remove_selectors=["#block-views-block-recipes-random-recipes"])


def blocks_of(page: CleanedPage, kind: str) -> list[dict]:
    return [b for b in page.blocks if b["type"] == kind]


def headings(page: CleanedPage) -> list[str]:
    return [b["text"] for b in blocks_of(page, "heading")]


# --------------------------------------------------------------------- page with every kind of boilerplate

@pytest.fixture
def lentil(fixture_text) -> CleanedPage:
    return clean_html(fixture_text("boilerplate_page.html"))


def test_boilerplate_removed(lentil):
    text = lentil.text()
    for junk in ["dataLayer", ".ad-slot", "Site header text", "All recipes", "cookies", "Advertisement",
                 "comment that must not appear", "Share on social media", "Hidden tracking text",
                 "Also hidden", "Popular this week", "Related recipes", "Bean stew", "Privacy", "analytics"]:
        assert junk not in text, junk


def test_title_and_block_order_kept(lentil):
    assert lentil.title == "Lentil Soup"
    assert [b["type"] for b in lentil.blocks] == [
        "heading", "paragraph",            # article header: h1 + byline
        "paragraph",                       # intro
        "heading", "list",                 # Ingredients
        "heading", "list",                 # Steps
        "heading", "table",                # Nutrition
        "code", "paragraph",               # <pre> and loose text
    ]
    assert headings(lentil) == ["Lentil Soup", "Ingredients", "Steps", "Nutrition"]


def test_inline_text_joined_naturally(lentil):
    assert lentil.blocks[2]["text"] == "A warming soup made with red lentils, carrots and cumin."


def test_lists_ordered_and_nested(lentil):
    ingredients, steps = blocks_of(lentil, "list")
    assert ingredients["ordered"] is False
    # the nested list ("or 1 sweet potato") follows its parent item
    assert ingredients["items"] == ["1 cup red lentils", "2 carrots, diced", "or 1 sweet potato",
                                    "1 tsp cumin"]
    assert steps["ordered"] is True
    assert steps["items"] == ["Rinse the lentils.", "Simmer everything for 20 minutes."]


def test_table_kept_as_rows_and_columns(lentil):
    (table,) = blocks_of(lentil, "table")
    assert table == {"type": "table", "caption": "Per serving", "header": ["Nutrient", "Amount"],
                     "rows": [["Calories", "230"], ["Protein", "14 g"]]}


def test_preformatted_text_keeps_line_breaks(lentil):
    (code,) = blocks_of(lentil, "code")
    assert code["text"] == "Tip:\n  keep the lid on"
    assert lentil.blocks[-1]["text"] == "Loose text directly inside the article."


# --------------------------------------------------------------------- Site A: Wikibooks (static MediaWiki)

@pytest.fixture
def hummus(fixture_text) -> CleanedPage:
    return clean_html(fixture_text("wikibooks_hummus.html"), **WIKIBOOKS)


def test_wikibooks_structure(hummus):
    assert hummus.title == "Cookbook:Hummus"
    assert headings(hummus)[:5] == ["Characteristics", "Selection and storage", "Techniques", "Use",
                                    "Recipes"]
    infobox = blocks_of(hummus, "table")[0]
    assert ["Category", "Condiments"] in infobox["rows"]
    techniques = blocks_of(hummus, "list")[0]
    assert techniques["items"][0] == "Use a high-powered blender instead of a food processor;"


def test_wikibooks_chrome_removed(hummus):
    text = hummus.text()
    assert "[edit]" not in text and "edit source" not in text      # section edit links
    assert "Main Page" not in text                                  # sidebar navigation
    assert "This page was last edited" not in text                  # footer
    assert "Levantine blend of sesame seed paste" in text           # article body kept


# --------------------------------------------------------------------- Food Hero (Drupal recipe page)

@pytest.fixture
def atole(fixture_text) -> CleanedPage:
    return clean_html(fixture_text("foodhero_atole.html"), **FOODHERO)


def test_foodhero_recipe_sections(atole):
    assert atole.title == "Atole"
    assert headings(atole) == ["Atole", "Ingredients", "Directions", "Notes"]
    directions = blocks_of(atole, "list")[0]
    assert directions["ordered"] is True
    assert directions["items"][0] == "Wash hands with soap and water."
    assert len(directions["items"]) == 7


def test_foodhero_br_separated_ingredients_stay_on_separate_lines(atole):
    i = [b.get("text") for b in atole.blocks].index("Ingredients")
    lines = atole.blocks[i + 1]["text"].split("\n")
    assert lines[0] == "¾ cup warm water"
    assert "1 teaspoon brown sugar, piloncillo or honey (see Notes)" in lines
    assert len(lines) == 7


def test_foodhero_menus_and_related_recipes_removed(atole):
    text = atole.text()
    assert "Gardening Calendar" not in text           # main menu
    assert "You might also like" not in text          # site-specific block, removed by selector
    assert "Great Gazpacho Soup" not in text


# --------------------------------------------------------------------- TheMealDB (layout tables)

def test_themealdb_layout_table_is_unwrapped(fixture_text):
    page = clean_html(fixture_text("themealdb_meal_raw.html"))
    assert page.title == "Teriyaki Chicken Casserole"
    (ingredients,) = blocks_of(page, "table")
    assert ingredients["rows"][0] == ["3/4 cup soy sauce", "1/2 cup water", "1/4 cup brown sugar"]
    assert "Instructions" in headings(page)


# --------------------------------------------------------------------- helpers

def test_missing_content_selector_falls_back_to_main(fixture_text):
    page = clean_html(fixture_text("boilerplate_page.html"), content_selector="#does-not-exist")
    assert page.title == "Lentil Soup"
    assert "Ingredients" in headings(page)


def test_collapse_whitespace():
    assert collapse("  a \n\t b c  ") == "a b c"
    assert collapse("") == ""
