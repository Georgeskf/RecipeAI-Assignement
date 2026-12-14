"""Entity resolution (Phase 2, Task 9): find the nodes that name one thing and merge them.

The extraction (Task 8) already makes one node per (type, normalized name), so "Chickpeas" and "chickpea"
are one node. What it cannot see are other spellings and other names of the same thing: "cornstarch" and
"corn starch", "Grated Cheddar Cheese" and "cheddar cheese", "Mexican cuisine" and "Mexico",
"fermentation" and "fermenting". Recipes are never merged: their identity is their page.

Three rules first, which need no model:

    spelling      same name without accents, punctuation and spaces, every word in the singular
                  (tomato purée / tomato puree, corn starch / cornstarch, Low Sodium / low-sodium)
    generic       a name that is another node's name plus a generic word (vegan cuisine -> vegan,
                  Atkins Diet -> atkins, creaming method -> creaming), and for regions the people or
                  cuisine name of a place (Mexican, Mexican cuisine -> Mexico; USA -> United States).
                  A region with no node for its place is renamed (Korean Cuisine -> Korea).
    preparation   an ingredient name that is another ingredient's name plus preparation words
                  (Grated Cheddar Cheese -> cheddar cheese, "onion, diced" -> onion). The words go to
                  the recipe edges' preparation. Words that make another product are not preparation:
                  ground beef, toasted sesame oil and dried basil stay.

Then the names' vectors (bge-m3, stored in kg_node.embedding) give candidate pairs of one type whose
names are close (cosine >= threshold). Close names are often different things (green / yellow bell
pepper, sesame oil / sesame seeds), so the vector only proposes. Pairs where one name is the other plus
words (onion / red onion) are not considered: a more specific name is another thing. Two checks decide:

    the words     after spelling, word order and word forms, the two names have the same words
                  (Boneless Chicken / Chicken Boneless, broiled / broiling, Monterey / Monterrey Jack,
                  powdered milk / milk powder); a word left over may only be a preparation word
    the model     prompts/resolve.txt, through the model cache (a second run asks nothing again)

Both must say yes. The local 7B model alone says "same" far too often (on the live graph: 478 of 605
close pairs, among them canned chicken / canned beef and celery salt / celery seed), and the word check
alone would merge some pairs the model rightly refuses.

Merging keeps the node said most often (then the shorter name); see GraphStore.merge. Every merge is a
kg_merge row with its method and reason, to be checked by hand.
"""

from __future__ import annotations

import json
import logging
import os
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from ..ai import ChatModel, EmbeddingModel
from ..ai.cache import ModelCache
from ..ai.prompts import load_prompt
from .ontology import _singular, _words, normalize_name
from .store import GraphStore, NodeInfo

log = logging.getLogger(__name__)

THRESHOLD = 0.85            # cosine of two names: under it, almost never the same thing (trial, Task 9)
BATCH = 256

# Leading (or after a comma) words that only say how an ingredient is cut or prepared. Not "crushed":
# crushed tomatoes and crushed red pepper are products of their own.
PREPARATION = set("""chopped diced minced sliced grated shredded peeled cubed halved quartered
julienned mashed beaten melted softened drained rinsed trimmed seeded pitted cored finely coarsely
roughly thinly freshly lightly packed sifted cooked""".split())

# Words that add nothing to a name of this type.
GENERIC = {
    "Region": {"cuisine", "cuisines", "recipes", "recipe", "food", "foods", "cooking", "area", "region",
               "the"},
    "Diet": {"cuisine", "diet", "recipes", "recipe", "food", "foods"},
    "Technique": {"method", "technique"},
}

# People / cuisine names of places, and other names of a place.
PLACES = {
    "african": "Africa", "asian": "Asia", "european": "Europe", "american": "United States",
    "usa": "United States", "us": "United States", "u s": "United States", "united states of america":
    "United States", "uk": "United Kingdom", "britain": "United Kingdom", "great britain": "United Kingdom",
    "british": "United Kingdom", "chinese": "China", "cuban": "Cuba", "dominican": "Dominican Republic",
    "ethiopian": "Ethiopia", "filipino": "Philippines", "french": "France", "german": "Germany",
    "ghanaian": "Ghana", "greek": "Greece", "hungarian": "Hungary", "indian": "India",
    "indonesian": "Indonesia", "irish": "Ireland", "israeli": "Israel", "italian": "Italy",
    "jamaican": "Jamaica", "japanese": "Japan", "korean": "Korea", "lebanese": "Lebanon",
    "liberian": "Liberia", "malaysian": "Malaysia", "marshallese": "Marshall Islands",
    "mexican": "Mexico", "middle eastern": "Middle East", "moroccan": "Morocco", "nigerian": "Nigeria",
    "norwegian": "Norway", "pakistani": "Pakistan", "persian": "Iran", "peruvian": "Peru",
    "polish": "Poland", "portuguese": "Portugal", "puerto rican": "Puerto Rico", "russian": "Russia",
    "samoan": "Samoa", "scandinavian": "Scandinavia", "somali": "Somalia", "spanish": "Spain",
    "swedish": "Sweden", "swiss": "Switzerland", "thai": "Thailand", "turkish": "Turkey",
    "vietnamese": "Vietnam", "mediterranean": "Mediterranean",
}


def loose_key(name: str) -> str:
    """'Tomato Purée' and 'tomato puree', 'corn starch' and 'cornstarch' give the same key."""
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return "".join(_singular(w) for w in re.findall(r"[a-z0-9]+", text))


def _plain(name: str) -> list[str]:
    text = unicodedata.normalize("NFKC", name).lower().replace("’", "'")
    return re.findall(r"[\w']+", text)


def generic_base(node: NodeInfo) -> tuple[str, bool] | None:
    """The name without its generic words, or the place it names (region): (name, is a place)."""
    words = [w for w in _plain(node.name) if w not in GENERIC.get(node.type, set())]
    if not words:
        return None
    base = " ".join(words)
    if node.type == "Region":
        for candidate in (base, " ".join(_plain(node.name))):
            if candidate in PLACES:
                return PLACES[candidate], True
    if node.type in GENERIC and base != " ".join(_plain(node.name)):
        return base, False
    return None


def preparation_base(name: str) -> tuple[str, str] | None:
    """'Grated Cheddar Cheese' -> ('cheddar cheese', 'grated'); 'onion, diced' -> ('onion', 'diced')."""
    head, _, tail = name.partition(",")
    words, after = _plain(head), [w for w in _plain(tail) if w != "and"]
    if any(w not in PREPARATION for w in after):
        return None
    before = []
    while words and words[0] in PREPARATION:
        before.append(words.pop(0))
    if not (before or after) or not words:
        return None
    return " ".join(words), " ".join(before + after)


_FILLER = {"and", "or", "of", "the", "a", "with", "for"}
_ENDINGS = ("ations", "ation", "ings", "ing", "ed", "es", "s", "e")


def _stem(word: str) -> str:
    for ending in _ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            return word[:-len(ending)]
    return word


def _close(a: str, b: str) -> bool:
    """One word in two forms or spellings: broiled / broiling, monterey / monterrey, pineappple /
    pineapple. Not: cold / cool, bleached / unbleached, salt / seed."""
    sa, sb = _stem(a), _stem(b)
    if sa == sb:
        return True
    return len(os.path.commonprefix([sa, sb])) >= 4 and SequenceMatcher(None, a, b).ratio() >= 0.8


def same_words(a: str, b: str) -> bool:
    """The two names have the same words, up to spelling, order and word form; a word left over may only
    be a preparation word (Boneless Chicken / chicken boneless, Shredded Boneless Chicken / boneless
    chicken). 'non-fat' and 'nonfat' are the same."""
    left = [w for w in _words(a) if w not in _FILLER]
    right = [w for w in _words(b) if w not in _FILLER]
    if not left or not right:
        return False
    for word in list(left):
        match = next((w for w in right if _close(word, w)), None)
        if match is not None:
            left.remove(word)
            right.remove(match)
    rest_left = [w for w in left if w not in PREPARATION]
    rest_right = [w for w in right if w not in PREPARATION]
    if rest_left and rest_right and _close("".join(rest_left), "".join(rest_right)):
        return True                                             # non fat / nonfat
    return not rest_left and not rest_right


def _best(a: NodeInfo, b: NodeInfo) -> tuple[NodeInfo, NodeInfo]:
    """(kept, merged): the name said most often, then the shorter one, then the older node."""
    keep = min((a, b), key=lambda n: (-n.evidence, len(n.name), n.id))
    return keep, (b if keep is a else a)


def _more_specific(a: str, b: str) -> bool:
    """One name is the other plus words: red onion / onion, Ceylon cinnamon / cinnamon."""
    wa, wb = set(_words(a)), set(_words(b))
    return wa != wb and (wa <= wb or wb <= wa)


@dataclass
class Decision:
    type: str
    a: str
    b: str
    score: float
    same: bool                    # the model
    reason: str
    cached: bool
    words: bool = False           # the word check


@dataclass
class ResolveResult:
    merged: Counter = field(default_factory=Counter)        # per method
    planned: list[tuple[str, str, str]] = field(default_factory=list)   # (method, kept, merged name)
    renamed: int = 0
    edges_moved: int = 0
    embedded: int = 0
    asked: int = 0                                          # pairs the model decided
    from_cache: int = 0
    decisions: list[Decision] = field(default_factory=list)


class Resolver:
    def __init__(self, store: GraphStore, *, cache: ModelCache, chat: ChatModel, embedder: EmbeddingModel,
                 threshold: float = THRESHOLD, dry_run: bool = False):
        self.store, self.cache, self.chat, self.embedder = store, cache, chat, embedder
        self.threshold, self.dry_run = threshold, dry_run
        self.prompt = load_prompt("resolve")
        self.result = ResolveResult()

    def run(self, types: list[str] | None = None) -> ResolveResult:
        self.by_spelling(types)
        self.by_generic_words(types)
        self.by_preparation(types)
        self.by_model(types)
        return self.result

    # ------------------------------------------------------------------ the rules

    def _merge(self, keep: NodeInfo, gone: NodeInfo, method: str, *, score: float | None = None,
               reason: str = "", preparation: str | None = None) -> bool:
        if self.dry_run:
            self.result.merged[method] += 1
            self.result.planned.append((method, keep.name, gone.name))
            return True
        moved = self.store.merge(keep.id, gone.id, method=method, score=score, reason=reason,
                                 preparation=preparation)
        if moved is None:
            return False
        self.result.merged[method] += 1
        self.result.planned.append((method, keep.name, gone.name))
        self.result.edges_moved += moved
        keep.evidence += gone.evidence
        return True

    def by_spelling(self, types: list[str] | None) -> None:
        groups: dict[tuple[str, str], list[NodeInfo]] = {}
        for node in self.store.nodes(types):
            groups.setdefault((node.type, loose_key(node.name)), []).append(node)
        for nodes in groups.values():
            keep = min(nodes, key=lambda n: (-n.evidence, len(n.name), n.id))
            for node in nodes:
                if node is not keep:
                    self._merge(keep, node, "spelling", reason=f"{node.name!r} is {keep.name!r} spelled "
                                                               f"another way")

    def _index(self, types: list[str] | None) -> tuple[list[NodeInfo], dict[tuple[str, str], NodeInfo]]:
        nodes = self.store.nodes(types)
        by_id = {n.id: n for n in nodes}
        by_key = {(n.type, n.key): n for n in nodes}
        for (type_, key), node_id in self.store.aliases().items():
            if (type_, key) not in by_key and node_id in by_id:
                by_key[(type_, key)] = by_id[node_id]                # a known other name finds its node
        return nodes, by_key

    def by_generic_words(self, types: list[str] | None) -> None:
        nodes, by_key = self._index(types)
        for node in nodes:
            found = generic_base(node)
            if found is None:
                continue
            base, is_place = found
            target = by_key.get((node.type, normalize_name(base)))
            if target is not None and target.id != node.id:
                why = f"{node.name!r} names the place {target.name!r}" if is_place else \
                      f"{node.name!r} is {target.name!r} with a generic word"
                self._merge(target, node, "region" if is_place else "generic", reason=why)
            elif target is None and is_place:
                if self.dry_run or self.store.rename(node.id, base, method="region",
                                                     reason=f"{node.name!r} names the place {base!r}"):
                    self.result.renamed += 1
                    by_key[(node.type, normalize_name(base))] = node

    def by_preparation(self, types: list[str] | None) -> None:
        if types and "Ingredient" not in types:
            return
        nodes, by_key = self._index(["Ingredient"])
        for node in nodes:
            found = preparation_base(node.name)
            if found is None:
                continue
            base, words = found
            target = by_key.get(("Ingredient", normalize_name(base)))
            if target is not None and target.id != node.id:
                self._merge(target, node, "preparation", preparation=words,
                            reason=f"{node.name!r} is {target.name!r}, {words}")

    # ------------------------------------------------------------------ vectors + the model

    def embed(self, types: list[str] | None = None) -> None:
        todo = self.store.missing_vectors(self.embedder.name)
        for start in range(0, len(todo), BATCH):
            part = todo[start:start + BATCH]
            vectors = self.cache.embed(self.embedder, [name for _, name in part], kind="document")
            ids = [node_id for node_id, _ in part]
            self.store.save_vectors(self.embedder.name, list(zip(ids, vectors, strict=True)))
            self.result.embedded += len(part)

    def decide(self, a: NodeInfo, b: NodeInfo) -> tuple[bool, str, bool]:
        """The model's answer for one pair (names in a fixed order, so the cache finds it again)."""
        first, second = sorted((a.name, b.name), key=str.lower)
        reply = self.cache.generate(self.chat, self.prompt.render(type=a.type.lower(), a=first, b=second),
                                    prompt_version=self.prompt.version, json=True)
        try:
            data = json.loads(reply.text)
        except ValueError:
            return False, "the reply is not JSON", reply.cached
        if not isinstance(data, dict):
            return False, "the reply is not a JSON object", reply.cached
        return data.get("same") is True, str(data.get("reason") or "")[:300], reply.cached

    def by_model(self, types: list[str] | None) -> None:
        self.embed(types)
        nodes = {n.id: n for n in self.store.nodes(types)}
        root: dict[int, int] = {}

        def find(node_id: int) -> int:
            while node_id in root:
                node_id = root[node_id]
            return node_id

        pairs = self.store.similar_pairs(self.threshold, types=types)
        log.info("resolution: %d candidate pairs (cosine >= %.2f)", len(pairs), self.threshold)
        for i, (a_id, b_id, score) in enumerate(pairs, 1):
            ra, rb = find(a_id), find(b_id)
            if ra == rb or ra not in nodes or rb not in nodes:
                continue
            a, b = nodes[ra], nodes[rb]
            if _more_specific(a.name, b.name) or loose_key(a.name) == loose_key(b.name):
                continue
            same, reason, cached = self.decide(a, b)
            words = same_words(a.name, b.name)
            self.result.asked += 1
            self.result.from_cache += cached
            self.result.decisions.append(Decision(a.type, a.name, b.name, round(score, 3), same, reason,
                                                  cached, words))
            if same and words:
                keep, gone = _best(a, b)
                if self._merge(keep, gone, "model", score=round(score, 3), reason=reason):
                    if not self.dry_run:
                        root[gone.id] = keep.id
            if i % 50 == 0:
                log.info("resolution: %d / %d pairs", i, len(pairs))
