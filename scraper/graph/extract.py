"""Graph extraction (Phase 2, Task 8): send chunks to the LLM, validate the reply against the ontology,
store what is valid with its evidence.

Not every chunk is worth a model call (3 to 60 s each on the local model). `target()` decides, from the
page and the chunk's heading, whether a chunk is extracted and which recipe it is about:

    Wikibooks     a recipe page (it has an ingredient list or a "... recipes" category): the recipe is the
                  page; an ingredient page (category "Ingredients"): no recipe, the facts are about the
                  ingredient (scientific name, origin, varieties). Category pages and pages about
                  equipment, techniques, units or cuisines are skipped.
    EatFresh      every page is one recipe.
    RecipeRadar   one result page lists ten recipes, one chunk each: the recipe is the chunk's heading,
                  its identity the recipe's own site (source_url). The page intro is skipped.

On every page the sections with nothing for the graph are skipped (references, links, galleries, recipe
lists, tips, storage, warnings), and chunks under MIN_TOKENS. The cooking steps (Procedure, Directions)
are skipped too: they are the slowest chunks (about 40 s each) and a trial on 73 chunks showed that they
mostly repeat the ingredient list (79 of their 96 edges were USES) and gave only 3 techniques.

`recheck_document()` validates the stored replies again (from the model cache, no model call) after a
change of the validation rules, and replaces what those chunks said in the graph.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass

from ..ai import ChatModel, Completion, ModelError
from ..ai.cache import ModelCache
from ..ai.prompts import load_prompt
from .ontology import Validated, validate_extraction
from .store import ChunkInfo, GraphStore, RecipeRef

MIN_TOKENS = 8
SKIP_HEADINGS = {
    "references", "see also", "external links", "gallery", "recipes", "chef's tips", "storage tips",
    "warnings", "safety", "care", "selection and storage", "seasonality", "serving", "procedure",
    "procedures", "steps",
}
SKIP_PREFIXES = ("notes", "external link")          # "Notes, tips, and variations" and its spellings
SKIP_WORDS = ("directions",)          # EatFresh: "Directions", "Slow Cooker Directions 6 hours"


@dataclass
class Target:
    """A chunk to extract, about this recipe (None: a chunk about an ingredient, no Recipe node)."""
    recipe: RecipeRef | None


def page_kind(site_id: str, title: str, fields: dict) -> str | None:
    """"recipe", "ingredient", or None for a page the graph does not use."""
    if site_id != "wikibooks":
        return "recipe"
    if title.startswith("Category:"):
        return None
    categories = [c.lower() for c in fields.get("categories") or []]
    if fields.get("ingredients") or any(c == "recipes" or c.endswith(" recipes") for c in categories):
        return "recipe"
    if "ingredients" in categories:
        return "ingredient"
    return None


def recipe_name(title: str) -> str:
    return title.removeprefix("Cookbook:").strip()


def target(chunk: ChunkInfo) -> Target | None:
    """Whether the chunk is extracted, and about which recipe; None to skip it."""
    if chunk.n_tokens < MIN_TOKENS:
        return None
    kind = page_kind(chunk.site_id, chunk.title, chunk.fields)
    if kind is None:
        return None
    path = list(chunk.heading_path)
    if chunk.site_id == "reciperadar":
        if not chunk.source_url or len(path) < 2:
            return None                                 # the result page's intro, not a recipe
        recipe = RecipeRef(path[1], chunk.source_url, chunk.page_id, chunk.site_id)
        section = path[2] if len(path) > 2 else ""
    else:
        recipe = (RecipeRef(recipe_name(chunk.title), chunk.url, chunk.page_id, chunk.site_id)
                  if kind == "recipe" else None)
        section = path[1] if len(path) > 1 else ""
    section = section.strip().lower()
    if section in SKIP_HEADINGS or section.startswith(SKIP_PREFIXES) or any(w in section for w in SKIP_WORDS):
        return None
    return Target(recipe)


@dataclass
class ExtractResult:
    document_id: int
    chunks: int = 0             # chunks extracted now
    skipped: int = 0            # chunks not worth a model call
    already: int = 0            # chunks done before with this prompt
    nodes: int = 0
    edges: int = 0
    rejected: int = 0
    bad_json: int = 0
    from_cache: int = 0
    seconds: float = 0.0


def extract_chunk(chunk: ChunkInfo, goal: Target, *, store: GraphStore, cache: ModelCache, chat: ChatModel,
                  prompt=None, recheck: bool = False) -> tuple[Validated, str, bool]:
    """One model call for one chunk, validated and saved. Returns what was kept, the status, and whether
    the reply came from the cache. `recheck`: the reply must come from the cache (never the model)."""
    prompt = prompt or load_prompt("extract")
    started = time.monotonic()
    name = goal.recipe.name if goal.recipe else None
    text = prompt.render(recipe=name or "none", title=recipe_name(chunk.title),
                         heading=" > ".join(chunk.heading_path), text=chunk.text)
    reply = cache.generate(_CacheOnly(chat.name) if recheck else chat, text, prompt_version=prompt.version,
                           json=True)
    try:
        data = json.loads(reply.text)
        status = "ok"
    except ValueError:
        data, status = None, "bad_json"
    if data is None:
        found = Validated()
        found.reject({"reply": reply.text[:300]}, "the reply is not JSON")
    else:
        found = validate_extraction(data, chunk.text, recipe=name)
    store.save(chunk, goal.recipe, found, model=chat.name, prompt_version=prompt.version, status=status,
               seconds=reply.seconds if reply.cached else time.monotonic() - started,
               input_tokens=reply.input_tokens, output_tokens=reply.output_tokens, cached=reply.cached,
               recheck=recheck)
    return found, status, reply.cached


class _CacheOnly:
    """A chat model that is never called: a recheck reads the cache, a miss is an error."""

    def __init__(self, name: str):
        self.name = name

    def generate(self, prompt: str, *, system: str | None = None, json: bool = False,
                 temperature: float = 0.0) -> Completion:
        raise ModelError("no cached reply for this chunk (extract it first)", retryable=False)


def recheck_document(document_id: int, *, store: GraphStore, cache: ModelCache, chat: ChatModel
                     ) -> ExtractResult:
    """Validate again the chunks of a document done with the current prompt, from their cached replies,
    and save the result in their place (edges no chunk proves any more are deleted)."""
    prompt = load_prompt("extract")
    result = ExtractResult(document_id)
    chunks = store.chunks(document_ids=[document_id])
    done = store.done([c.id for c in chunks], prompt.version)
    for chunk in chunks:
        goal = target(chunk)
        if goal is None or chunk.id not in done:
            result.skipped += 1
            continue
        found, status, _ = extract_chunk(chunk, goal, store=store, cache=cache, chat=chat, prompt=prompt,
                                         recheck=True)
        result.chunks += 1
        result.nodes += len(found.nodes)
        result.edges += len(found.edges)
        result.rejected += len(found.rejected)
        result.bad_json += status == "bad_json"
        result.from_cache += 1
    return result


def extract_document(document_id: int, *, store: GraphStore, cache: ModelCache, chat: ChatModel
                     ) -> ExtractResult:
    """Extract every wanted chunk of one document version that is not done yet with the current prompt.

    Each chunk is saved as soon as it is done, so a job stopped in the middle (model error, worker
    restart) continues with the chunks that are left. A ModelError is raised to the job, which retries.
    """
    prompt = load_prompt("extract")
    result = ExtractResult(document_id)
    chunks = store.chunks(document_ids=[document_id])
    done = store.done([c.id for c in chunks], prompt.version)
    for chunk in chunks:
        goal = target(chunk)
        if goal is None:
            result.skipped += 1
            continue
        if chunk.id in done:
            result.already += 1
            continue
        started = time.monotonic()
        found, status, cached = extract_chunk(chunk, goal, store=store, cache=cache, chat=chat, prompt=prompt)
        result.seconds += time.monotonic() - started
        result.chunks += 1
        result.nodes += len(found.nodes)
        result.edges += len(found.edges)
        result.rejected += len(found.rejected)
        result.bad_json += status == "bad_json"
        result.from_cache += cached
    return result


def to_extract(store: GraphStore, *, sites: list[str] | None = None,
               document_ids: list[int] | None = None) -> dict[int, int]:
    """Documents with chunks still to extract with the current prompt: {document id: chunks to do}."""
    prompt = load_prompt("extract")
    wanted = [c for c in store.chunks(sites=sites, document_ids=document_ids) if target(c) is not None]
    done = store.done([c.id for c in wanted], prompt.version)
    todo: dict[int, int] = {}
    for chunk in wanted:
        if chunk.id not in done:
            todo[chunk.document_id] = todo.get(chunk.document_id, 0) + 1
    return todo
