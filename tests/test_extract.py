"""Site-specific fields extracted with the selectors from config/sites.yaml, on saved pages."""

from scraper.extract import extract_fields, extract_from_html


def test_eatfresh_fields(sites, fixture_text):
    f = extract_from_html(fixture_text("eatfresh_cilantro_pesto.html"), sites["eatfresh"].fields)
    assert f["servings"] == 8
    assert f["ready_in"] == "10 minutes"
    assert f["calories"] == 100
    assert f["ingredients"][1] == "1 / 4 cup Water"
    assert len(f["ingredients"]) == 8
    assert f["steps"] == ["Combine all ingredients in a food processor or strong blender.", "Process until smooth."]
    assert "Vegan" in f["diet"]


def test_wikibooks_fields(sites, fixture_text):
    f = extract_from_html(fixture_text("wikibooks_recipe_cake.html"), sites["wikibooks"].fields)
    assert f["servings"] == "8–10"                                   # from the infobox table
    assert f["time"].startswith("Prep: 20 minutes")
    assert f["ingredients"][0] == "1 cup (240 g / 8.5 oz) butter"    # list under the "Ingredients" heading
    assert len(f["ingredients"]) == 8
    assert f["steps"][0].startswith("Preheat oven")
    assert "Recipes for cake" in f["categories"]


def test_reciperadar_fields_one_object_per_recipe(sites, fixture_text):
    f = extract_from_html(fixture_text("reciperadar_chickpea_page2_rendered.html"), sites["reciperadar"].fields)
    assert f["results"] == 250
    assert len(f["recipes"]) == 10
    first = f["recipes"][0]
    assert first["title"] == "Chickpea, Sun-dried Tomato and Feta Salad"
    assert first["source_url"].startswith("https://tastykitchen.com/")
    assert first["ingredients"][0] == "weight Canned Chickpeas, Rinsed And Drained"
    assert first["quantities"][0] == "425 g"


def test_missing_fields_are_left_out():
    from bs4 import BeautifulSoup

    soup = BeautifulSoup("<h1>Toast</h1><p>Serves: two</p>", "lxml")
    specs = {"servings": {"selector": "p", "pattern": r"Serves:\s*(\d+)", "type": "int"},
             "calories": {"selector": ".nutrition"}, "steps": {"section": "Steps"},
             "info": {"kv_table": "table.infobox"}}
    assert extract_fields(soup, specs) == {}


def test_number_conversion():
    from bs4 import BeautifulSoup

    soup = BeautifulSoup("<p class=c>Calories 1,250</p><p class=w>2.5 kg</p>", "lxml")
    specs = {"cal": {"selector": ".c", "type": "int"}, "w": {"selector": ".w", "type": "float"}}
    assert extract_fields(soup, specs) == {"cal": 1250, "w": 2.5}
