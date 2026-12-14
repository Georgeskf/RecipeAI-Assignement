# Entity resolution: 20 merges checked by hand

`graph resolve` on the full graph (Task 9, 14 December 2026) merged **363 nodes** into others and renamed
4 regions (367 `kg_merge` rows): non-recipe nodes went from 4,572 to 4,209. The sample below is 20 rows of
`kg_merge` drawn at random (`ORDER BY random()` after `setseed(0.42)`), each checked against the two names
and the pages they came from.

| # | Type | Merged | Into | Method | Cosine | Verdict |
|---|---|---|---|---|---|---|
| 226 | Ingredient | cooked wild rice | Wild Rice | preparation | | ✅ the same rice, cooked |
| 252 | Equipment | zip-top plastic bag | plastic zip-top bag | model | 0.990 | ✅ word order |
| 335 | Ingredient | Allspice ground | ground allspice | model | 0.883 | ✅ word order |
| 348 | Ingredient | cloves garlic | Garlic Cloves | model | 0.873 | ✅ word order |
| 340 | Ingredient | red split lentils | Split Red Lentils | model | 0.879 | ✅ word order |
| 128 | Ingredient | cooked bulgur wheat | bulgur wheat | preparation | | ✅ |
| 272 | Ingredient | Granny Smith Apple | Apple Granny Smith | model | 0.955 | ✅ word order |
| 42 | Ingredient | Boneless, Skinless Chicken Thighs | boneless skinless chicken thighs | spelling | | ✅ punctuation |
| 46 | Ingredient | creme fraiche | crème fraîche | spelling | | ✅ accents |
| 307 | Ingredient | Mexican Blended Cheeses | Mexican Blend Cheese | model | 0.911 | ✅ word form |
| 65 | Ingredient | whole grain mustard | whole-grain mustard | spelling | | ✅ hyphen |
| 63 | Ingredient | heart of palm | hearts of palm | spelling | | ✅ plural |
| 199 | Ingredient | grated nutmeg | nutmeg | preparation | | ✅ "grated" moved to the recipe edge |
| 57 | Region | South(east) Asia | Southeast Asia | spelling | | ❌ "South(east)" means South *or* Southeast Asia: wider than what it was merged into |
| 93 | Region | Nigerian | Nigeria | region | | ✅ people -> place |
| 304 | Technique | broiling | broiled | model | 0.916 | ✅ word form |
| 139 | Ingredient | thinly sliced celery | Celery | preparation | | ✅ |
| 296 | Ingredient | Cloves ground | ground cloves | model | 0.921 | ✅ word order |
| 231 | Ingredient | Diced Carrot | carrots | preparation | | ✅ |
| 216 | Ingredient | Sliced Strawberries | Strawberries | preparation | | ✅ |

**19 of 20 correct (95 %).** The wrong one is a rule merge: the spelling rule removes punctuation, and
here the parentheses carried meaning.

## Other errors found while checking

- **vanillin -> vanilla** (#364, model): vanillin is the flavour compound, not vanilla. The word check
  takes the two words for spellings of one (same first letters, 80 % alike), and the model said yes.
- **The model alone would have merged far more.** Of the 605 close pairs in the first dry run it called
  478 "the same", among them canned chicken / canned beef, celery salt / celery seed, medium pot / large
  pot, bleached / unbleached flour and hot / sweet Italian sausage. That is why a model merge also needs
  the word check (`same_words`): only 163 pairs passed both. In the other direction the model stopped
  pairs the word check let through, such as Pepperoni / Pepperoncini and cooking / cooked.
- **Preparation is not identity**, as the ontology says: sliced, chopped, diced and grated tomatoes all
  went to "tomato", with the word kept on the recipe's `USES` edge. Products stay apart: crushed, stewed,
  sun-dried, fire-roasted and Roma tomatoes are their own nodes ("crushed" was taken off the preparation
  words after the dry run, because "crushed tomatoes" is a canned product).

## How to check again

```bash
docker compose exec api python -m scraper.admin graph merges --sample 20      # 20 random merges
docker compose exec api python -m scraper.admin graph merges --method model   # every model merge
docker compose exec api python -m scraper.admin graph resolve --dry-run       # what a new run would do
```
