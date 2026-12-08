"""Cited answers (Phase 2, Task 5): prompt, citation check, refusals. The LLM is FakeChat."""

import json

import pytest

from scraper.ai.fake import FakeChat
from scraper.rag.answer import REFUSAL, answer_question, check_citations, format_sources, parse_reply
from scraper.rag.hybrid import HybridHit

WIKI = "https://en.wikibooks.org/wiki/Cookbook:Hummus"
RADAR = "https://www.reciperadar.com/#search&include=chickpea"


def hit(chunk_id, url, path, text, version=1):
    return HybridHit(chunk_id, chunk_id * 10, "wikibooks", url, version, "sections", path, text, None, 0.03,
                     keyword_rank=chunk_id, vector_rank=chunk_id)


HITS = [hit(1, WIKI, ["Hummus", "Ingredients"], "- 3/4 cup (175 g) tahini\n- 1 lemon", version=2),
        hit(2, RADAR, ["RecipeRadar: chickpea", "Creamy Hummus"], "Ingredients:\n- 4 Tablespoons Tahini"),
        hit(3, WIKI, ["Hummus", "Procedure"], "Blend everything until smooth.", version=2)]


def reply(answer="", refused=False, sources=None):
    return FakeChat(json.dumps({"answer": answer, "sources": sources or [], "refused": refused}))


# --------------------------------------------------------------------------- pure parts


def test_citations_to_sources_that_were_not_retrieved_are_removed():
    text, used, dropped = check_citations("Use 175 g of tahini [1][7]. Blend it [3, 9]. Serve [0].", 3)
    assert text == "Use 175 g of tahini [1]. Blend it [3]. Serve."
    assert used == [1, 3] and dropped == 3


def test_citation_order_is_first_use():
    assert check_citations("A [3]. B [1][3]. C [2].", 3)[1] == [3, 1, 2]


def test_replies_that_are_not_clean_json():
    assert parse_reply('{"answer": "Yes [1].", "sources": [1], "refused": false}') == ("Yes [1].", False, [1])
    assert parse_reply('{"answer": "Yes.", "sources": ["2", "x", 3]}') == ("Yes.", False, [2, 3])
    assert parse_reply('{"refused": true}') == ("", True, [])
    assert parse_reply("Plain text [2].") == ("Plain text [2].", False, [])
    assert parse_reply("[1, 2]") == ("", True, [])                 # JSON, but not an object


def test_sources_are_numbered_with_heading_path_and_url():
    text = format_sources(HITS[:2])
    assert text.startswith(f"[1] Hummus > Ingredients ({WIKI})\n- 3/4 cup (175 g) tahini")
    assert f"\n\n[2] RecipeRadar: chickpea > Creamy Hummus ({RADAR})\n" in text


# --------------------------------------------------------------------------- with the cache (database)


@pytest.fixture
def cache(db_engine):
    from scraper.ai.cache import ModelCache
    return ModelCache(db_engine)


@pytest.mark.integration
def test_a_cited_answer(cache):
    chat = reply("Use 3/4 cup (175 g) of tahini [1].")
    a = answer_question("How much tahini goes in hummus?", HITS, chat=chat, cache=cache)
    assert not a.refused and a.answer == "Use 3/4 cup (175 g) of tahini [1]."
    c, = a.citations
    assert (c.n, c.url, c.version, c.heading_path) == (1, WIKI, 2, ["Hummus", "Ingredients"])
    assert c.excerpt.startswith("- 3/4 cup (175 g) tahini")
    assert [s["n"] for s in a.sources] == [1, 2, 3] and a.sources[1]["url"] == RADAR
    assert a.prompt_version.startswith("answer@") and a.model == "fake-chat"
    assert "[3] Hummus > Procedure" in chat.calls[0] and "How much tahini goes in hummus?" in chat.calls[0]


@pytest.mark.integration
def test_a_multi_source_answer_cites_both_pages(cache):
    chat = reply("Wikibooks uses 175 g of tahini [1], the RecipeRadar recipe 4 tablespoons [2].")
    a = answer_question("Compare the tahini in the hummus recipes", HITS, chat=chat, cache=cache)
    assert [c.url for c in a.citations] == [WIKI, RADAR]


@pytest.mark.integration
def test_listed_sources_are_added_when_the_text_has_no_markers(cache):
    chat = reply("3/4 cup (175 g) tahini", sources=[1, 8])           # the real qwen2.5 reply, plus a bad one
    a = answer_question("How much tahini goes in hummus?", HITS, chat=chat, cache=cache)
    assert not a.refused and a.answer == "3/4 cup (175 g) tahini [1]"
    assert [c.n for c in a.citations] == [1] and a.dropped_citations == 1


@pytest.mark.integration
def test_listed_sources_not_cited_in_the_text_are_still_citations(cache):
    a = answer_question("Tahini?", HITS, chat=reply("Use 175 g [1].", sources=[1, 2]), cache=cache)
    assert [c.n for c in a.citations] == [1, 2]


@pytest.mark.integration
def test_the_model_refuses_when_the_sources_do_not_say(cache):
    a = answer_question("What wine goes with hummus?", HITS, chat=reply(refused=True), cache=cache)
    assert a.refused and a.answer == REFUSAL and a.citations == []


@pytest.mark.integration
def test_an_answer_without_any_valid_citation_is_not_trusted(cache):
    a = answer_question("How much tahini?", HITS, chat=reply("About half a cup [8]."), cache=cache)
    assert a.refused and a.answer == REFUSAL and a.dropped_citations == 1
    b = answer_question("How much lemon?", HITS, chat=reply("One lemon."), cache=cache)   # no citation at all
    assert b.refused


@pytest.mark.integration
def test_no_sources_means_a_refusal_without_calling_the_model(cache):
    chat = reply("anything [1].")
    a = answer_question("How do I make sushi?", [], chat=chat, cache=cache)
    assert a.refused and chat.calls == []


@pytest.mark.integration
def test_the_same_question_and_sources_come_from_the_cache(cache):
    chat = reply("Use 175 g [1].")
    first = answer_question("How much tahini?", HITS, chat=chat, cache=cache)
    second = answer_question("How much tahini?", HITS, chat=chat, cache=cache)
    assert len(chat.calls) == 1 and second.cached and second.answer == first.answer
    answer_question("How much tahini?", HITS[:2], chat=chat, cache=cache)     # other sources: asked again
    assert len(chat.calls) == 2
