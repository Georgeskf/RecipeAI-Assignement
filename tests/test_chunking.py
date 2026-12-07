"""Chunking (Phase 2, Task 2): structure-aware sections and sentence-aware windows."""

import pytest

from scraper.rag.chunking import SCHEMES, Scheme, chunk_document, clean_title, count_tokens, split_sentences


def heading(text, level=2):
    return {"type": "heading", "level": level, "text": text}


def para(text):
    return {"type": "paragraph", "text": text}


def items(*values):
    return {"type": "list", "ordered": False, "items": list(values)}


def table(header, rows):
    return {"type": "table", "header": header, "rows": rows}


HUMMUS = [
    heading("Hummus", 1),
    para("Hummus is a dip made from chickpeas. It comes from the Middle East and is eaten with bread."),
    heading("Ingredients"),
    items("1 can chickpeas", "2 tbsp tahini", "1 lemon", "1 clove garlic", "salt"),
    heading("Procedure"),
    para("Drain the chickpeas and keep the liquid. " * 12),
    heading("Variations", 3),
    para("Add roasted red peppers for a sweeter dip. " * 10),
]


def test_heading_paths_follow_the_page_structure():
    chunks = chunk_document("Hummus", HUMMUS, scheme="sections")
    paths = [c.heading_path for c in chunks]
    assert ["Hummus", "Procedure"] in paths
    assert ["Hummus", "Procedure", "Variations"] in paths          # h3 under its h2
    assert all(p[0] == "Hummus" for p in paths)
    assert [c.position for c in chunks] == list(range(len(chunks)))


def test_small_sections_are_merged_but_keep_their_heading():
    chunks = chunk_document("Hummus", HUMMUS, scheme="sections")
    first = chunks[0]
    assert first.heading_path == ["Hummus"]                       # intro + Ingredients, both short
    assert "Ingredients:\n- 1 can chickpeas" in first.text
    assert not any(c.heading_path == ["Hummus", "Ingredients"] for c in chunks)


def test_large_sections_are_cut_between_blocks_or_sentences_never_mid_sentence():
    long_text = " ".join(f"Step {i} is to stir the pot slowly." for i in range(200))
    chunks = chunk_document("Soup", [heading("Method"), para(long_text)], scheme="sections")
    assert len(chunks) > 1
    assert all(c.n_tokens <= SCHEMES["sections"].max_tokens for c in chunks)
    assert all(c.text.endswith(".") for c in chunks)               # every piece ends at a sentence end
    assert " ".join(c.text for c in chunks).split() == long_text.split()   # nothing lost or repeated


def test_a_long_table_is_cut_between_rows_with_the_header_repeated():
    rows = [[f"Nutrient {i}", f"{i} g", f"{i}%"] for i in range(150)]
    chunks = chunk_document("Facts", [table(["Nutrient", "Amount", "Daily value"], rows)], scheme="sections")
    assert len(chunks) > 1
    seen = []
    for c in chunks:
        lines = c.text.split("\n")
        assert lines[0] == "Nutrient | Amount | Daily value"           # header in every part
        for line in lines[1:]:
            assert line.count(" | ") == 2                               # every row whole
            seen.append(line)
    assert seen == [" | ".join(r) for r in rows]                        # all rows, in order, once


def test_a_single_huge_row_stays_whole():
    huge = ["x " * 600, "y"]
    chunks = chunk_document("T", [table(["a", "b"], [["1", "2"], huge])], scheme="sections")
    assert any(c.text.endswith(" | y") and c.n_tokens > 400 for c in chunks)


def test_long_lists_are_cut_between_items():
    values = [f"ingredient number {i} chopped finely" for i in range(120)]
    chunks = chunk_document("Big", [heading("Ingredients"), items(*values)], scheme="sections")
    assert len(chunks) > 1
    lines = [line for c in chunks for line in c.text.split("\n")]
    assert lines == [f"- {v}" for v in values]


def test_windows_overlap_and_stay_inside_a_section():
    text = " ".join(f"Sentence number {i} about chickpeas." for i in range(80))
    blocks = [heading("A"), para(text), heading("B"), para("Only one sentence here.")]
    chunks = chunk_document("Doc", blocks, scheme="windows")
    a = [c for c in chunks if c.heading_path == ["Doc", "A"]]
    assert len(a) > 2
    assert all(c.n_tokens <= SCHEMES["windows"].max_tokens for c in a)
    for left, right in zip(a, a[1:], strict=False):
        left_lines, right_lines = left.text.split("\n"), right.text.split("\n")
        shared = [line for line in right_lines if line in left_lines]
        assert shared and shared == left_lines[-len(shared):] == right_lines[:len(shared)]   # whole sentences
        assert count_tokens("\n".join(shared)) <= SCHEMES["windows"].overlap_tokens + 2
    assert [c.text for c in chunks if c.heading_path == ["Doc", "B"]] == ["Only one sentence here."]


def test_windows_cover_every_sentence():
    text = " ".join(f"Line {i} of the method." for i in range(60))
    chunks = chunk_document("Doc", [para(text)], scheme="windows")
    covered = {s for c in chunks for s in c.text.split("\n")}
    assert covered == set(split_sentences(text))


def test_recipe_facts_reuse_the_selector_fields():
    fields = {"servings": 4, "ready_in": "12 minutes", "calories": 157, "diet": ["Vegan", "Low Sodium"],
              "ingredients": ["oats"]}
    chunks = chunk_document("Oatmeal", [para("Tasty.")], fields)
    assert chunks[0].heading_path == ["Oatmeal", "Recipe facts"]
    assert chunks[0].text == "Servings: 4\nReady in: 12 minutes\nCalories: 157\nDiet: Vegan, Low Sodium"


def test_reciperadar_chunks_come_from_the_recipe_fields():
    fields = {"recipes": [
        {"title": "Chicken and rice", "author": "Beth", "calories": 470, "quantities": ["2", "680 g"],
         "ingredients": ["tablespoons butter", "chicken breast"], "source_url": "https://example.com/chicken"},
        {"title": "Rice pudding", "quantities": [], "ingredients": ["rice", "milk"], "source_url": None},
    ]}
    broken_blocks = [para("2"), para("tablespoons butter")]           # ignored: the fields are cleaner
    chunks = chunk_document("RecipeRadar: rice", broken_blocks, fields)
    assert [c.heading_path for c in chunks] == [["RecipeRadar: rice", "Chicken and rice"],
                                                ["RecipeRadar: rice", "Rice pudding"]]
    assert chunks[0].text == ("Recipe: Chicken and rice\nBy: Beth\nCalories: 470\nIngredients:\n"
                              "- 2 tablespoons butter\n- 680 g chicken breast")
    assert chunks[0].source_url == "https://example.com/chicken"
    assert chunks[1].text.endswith("- rice\n- milk")


def test_a_heading_repeating_the_title_is_not_in_the_path():
    chunks = chunk_document("Oatmeal with Apples",
                            [heading("Oatmeal with Apples", 2), heading("Ingredients", 3), items("oats") ,
                             para("x " * 60)], scheme="sections")
    assert chunks[0].heading_path == ["Oatmeal with Apples", "Ingredients"]


def test_wiki_namespace_is_removed_from_the_title():
    assert clean_title("Cookbook:Hummus (Greek)") == "Hummus (Greek)"
    assert clean_title("RecipeRadar: recipes with rice") == "RecipeRadar: recipes with rice"
    assert clean_title("  ") == "Untitled"


def test_embedding_text_and_hash_include_the_heading_path():
    a, = chunk_document("Hummus", [heading("Ingredients"), items("salt")], scheme="sections")
    b, = chunk_document("Falafel", [heading("Ingredients"), items("salt")], scheme="sections")
    assert a.embed_text == "Hummus > Ingredients\n- salt"
    assert a.content_hash != b.content_hash                         # same words, different recipe


@pytest.mark.parametrize("scheme", list(SCHEMES))
def test_deterministic_and_empty(scheme):
    assert chunk_document("Hummus", HUMMUS, scheme=scheme) == chunk_document("Hummus", HUMMUS, scheme=scheme)
    assert chunk_document("Empty", [], scheme=scheme) == []
    assert chunk_document("Empty", [heading("Only a heading")], scheme=scheme) == []


def test_token_estimate():
    assert count_tokens("") == 0
    assert count_tokens("one two three four five six seven eight nine ten") == 13
    assert isinstance(SCHEMES["windows"], Scheme)
