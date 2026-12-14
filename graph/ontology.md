# Ontology of the recipe knowledge graph

This document fixes what the knowledge graph may contain: the **node types**, the **edge types** (and which
node types each edge may connect), the **identity rules** that decide when two names are the same node, and
the **provenance** every fact must carry. The extraction (Task 8) and the validator in
[`scraper/graph/ontology.py`](../scraper/graph/ontology.py) follow it exactly: anything outside these rules
is rejected, never stored.

## Why a graph

The evaluation (Task 6) showed that plain retrieval fails on **multi-hop** questions (38% correct): the
second page needed for the answer shares no words with the question. Example: *"African Salad II uses the
fresh leaves of a Nigerian plant. What is that plant's scientific name?"* The recipe page names **utazi**;
only the Utazi page gives *Gongronema latifolium*. In the graph this is one hop:

```
(Recipe) African Salad II --USES--> (Ingredient) utazi {scientific_name: Gongronema latifolium}
```

## Node types (6)

| Type | What it is | Properties | Examples (from the crawled pages) |
|---|---|---|---|
| **Recipe** | a dish with its own page or its own entry on a result page | - (url, site set by the code) | Hummus (Greek), Canjeero (Somali Pancake), Wasabi Avocado Hummus (RecipeRadar), Slow Cooker Lentil Soup (EatFresh) |
| **Ingredient** | something that goes into a dish: food, spice, prepared product | `scientific_name`, `description` | tahini, self-rising flour, utazi, Ceylon cinnamon, sour cream |
| **Region** | a country or area, used for cuisines and for where an ingredient comes from | - | Somalia, Greece, Nigeria, Hungary |
| **Technique** | a way of cooking or preparing | - | bake, ferment, deep-fry, purée |
| **Equipment** | a tool or appliance | - | food processor, griddle, slow cooker, pie pan |
| **Diet** | a diet a recipe suits | - | vegan, vegetarian, gluten-free, dairy-free |

## Edge types (10)

| Edge | From → To | Properties | Example (quote from the page) |
|---|---|---|---|
| **USES** | Recipe → Ingredient | `quantity`, `unit`, `preparation` | Canjeero → self-rising flour, 1 cup (*"1 cup self-rising flour"*) |
| **PRODUCES** | Recipe → Ingredient | `quantity`, `unit` | Self-rising Flour (recipe) → self-rising flour, 1 cup (*"Yield 1 cup"*) |
| **FROM_REGION** | Recipe → Region | - | Canjeero → Somalia (*"Cuisine Somali"*) |
| **USES_TECHNIQUE** | Recipe → Technique | - | Canjeero → ferment (*"The fermentation step is crucial"*) |
| **NEEDS_EQUIPMENT** | Recipe → Equipment | - | Canjeero → griddle (*"Griddle or non-stick frying pan"*) |
| **SUITS_DIET** | Recipe → Diet | - | Slow Cooker Lentil Soup → vegan (*"Diet: Dairy-free, Gluten-free, ..., Vegan"*) |
| **MADE_FROM** | Ingredient → Ingredient | - | tahini → sesame seed (*"tahini (ground sesame seeds)"*) |
| **VARIANT_OF** | Ingredient → Ingredient | - | Ceylon cinnamon → cinnamon |
| **ORIGINATES_IN** | Ingredient → Region | - | paprika → Hungary (*"Hungary is probably the world's leading producer of paprika"*), utazi → Nigeria |
| **LINKS_TO** | Recipe → Recipe or Ingredient | - | Apple Pie I → Apple Pie II; built from the Phase 1 `links` table, **not** by the LLM (bonus, Task 12) |

Rules for edges:

- An edge may only connect the node types listed for it; `USES` from an Ingredient, for example, is
  rejected.
- Every edge carries a **quote**: a short piece of the chunk's text that states it. A quote that is not in
  the chunk is rejected (the model invented it).
- Quantities are kept as written (`"¾"`, `"1 1/2"`, `"2½"`), with the unit apart (`"cup"`, `"tbsp"`, `"g"`).
  When a page gives two units, the first one is kept and the quote holds both.
- One edge per (source, target, type). The same fact found again in another chunk adds evidence to the
  same edge, not a new edge.

## Identity rules: when two names are one node

1. **A Recipe is its page.** Its identity is the page URL. On RecipeRadar, where one result page lists 10
   recipes, it is the recipe's own `source_url`. Two pages called "Hummus" are two nodes; the same recipe
   seen on two result pages (same source URL) is one node. The LLM never creates other recipes: a recipe it
   only *mentions* is reached through `LINKS_TO`.
2. **Every other node is identified by (type, normalized name).** The normalized name is lowercase, has
   single spaces, and puts the last word in the singular (`"Chickpeas"` → `chickpea`, `"Tomatoes"` →
   `tomato`), keeping words like hummus, couscous and molasses as they are. The LLM gives the name without
   quantity or preparation: `"2 cloves Garlic, minced"` → garlic (`preparation: minced`).
3. **Other names become aliases.** The aliases are stored in `kg_alias` and point to one node: utazi /
   arokeke, chickpea / garbanzo bean, self-rising flour / self-raising flour, cilantro / coriander leaf.
   An alias belongs to one node per type.
4. **Regions are places, not adjectives.** "Somali", "Greek" and "Hungarian" become Somalia, Greece and
   Hungary.
5. **Variants and products stay separate.** Ceylon cinnamon is not cinnamon (`VARIANT_OF`), tahini is not
   sesame seed (`MADE_FROM`), and self-rising flour is not flour (`MADE_FROM`). Merging them would give
   wrong answers to questions like "which two kinds of cinnamon...".
6. **The same name in two types is two nodes.** "Ferment" the Technique and a hypothetical ingredient
   with that name are not merged.
7. **Merging different names that are not listed as aliases** (spelling variants, "corn starch" vs
   "cornstarch", "Grated Cheddar Cheese" vs "cheddar cheese") is entity resolution (Task 9,
   `scraper/graph/resolve.py`): rules for spelling, generic words, places and preparation words, then
   close names (embeddings) that the model and a word check both call the same. Preparation is not
   identity ("grated" moves to the recipe's edge), products are ("crushed tomatoes" stays). The merged
   name becomes an alias; 20 merges are checked by hand in [`merges.md`](merges.md).

## Provenance

Every node and every edge has at least one **evidence** row (`kg_evidence`): the chunk, the document
version, the URL, the quote, the model and the prompt version that produced it. An answer from the graph
can therefore always cite the page a fact came from, like the RAG answers do. When a page gets a new
version, the evidence from its old version is removed once the new one is extracted; an edge or node
with no evidence left is deleted (Task 9). `LINKS_TO` edges are built from the links table; their evidence
is the chunk holding the link text.

## Tables (PostgreSQL)

| Table | One row per | Key columns |
|---|---|---|
| `kg_node` | node | `type`, `name`, `key` (normalized name, or URL for a Recipe), `properties` (JSON), `page_id` for Recipes, `embedding` of the name (Task 9); unique (type, key) |
| `kg_alias` | other name of a node | `node_id`, `type`, `key`, `alias`; unique (type, key) |
| `kg_edge` | relationship | `source_id`, `target_id`, `type`, `properties` (JSON); unique (source, target, type); indexed on both ends for `WITH RECURSIVE` traversal |
| `kg_evidence` | fact found in a chunk | `node_id` or `edge_id` (exactly one), `chunk_id`, `document_id`, `version`, `url`, `quote`, `model`, `prompt_version` |
| `kg_merge` | node merged into another (Task 9) | `kept_id`, `kept_name`, `merged_name`, `method` (spelling, generic, region, preparation, model), `score`, `reason` |

Deleting a chunk or a document version deletes its evidence (cascade).

## Extraction format (what the LLM returns for one chunk)

Prompt: [`scraper/ai/prompts/extract.txt`](../scraper/ai/prompts/extract.txt). The model is told which
recipe the chunk is about; that recipe is **node `"r"`, added by the code**, so the model cannot leave it
out or misname it, and it can create no other Recipe.

```json
{
  "nodes": [
    {"id": "n1", "type": "Ingredient", "name": "self-rising flour"},
    {"id": "n2", "type": "Equipment", "name": "griddle"}
  ],
  "edges": [
    {"source": "r", "target": "n1", "type": "USES", "properties": {"quantity": "1", "unit": "cup"},
     "quote": "1 cup self-rising flour"},
    {"source": "r", "target": "n2", "type": "NEEDS_EQUIPMENT", "quote": "Griddle or non-stick frying pan"}
  ]
}
```

The validator (`validate_extraction`) keeps what follows the rules and lists everything it drops with a
reason:

| Dropped whole | Dropped alone (the node or edge is kept) |
|---|---|
| unknown node or edge type; an edge between the wrong node types (`USES` from an Ingredient) | a property the type does not have (`quantity` on an Ingredient: it belongs to the `USES` edge) |
| an edge whose quote is not in the chunk (invented) | a property whose value is not in the chunk and has no quote from it; a description shorter than 4 words ("diced") |
| an edge to a node id that does not exist; a duplicate edge | an alias with digits or over 4 words (an ingredient line) or a more / less specific name ("self-rising flour" is not "flour") |
| a Recipe other than the chunk's own | the ingredient's own name inside `unit` / `preparation` ("clove Garlic" → "clove"); a `unit` that is not a measure becomes the preparation ("diced", "Small, diced") |

Small models often put properties next to the fields (`{"name": "paprika", "description": ...}`); a known
property is moved into `properties` instead of losing the node and every edge to it. Quotes are compared
on letters and digits only, so `"Cuisine Somali"` matches the table text `"Cuisine | Somali"`.

## Trial on real chunks

`qwen2.5:7b-instruct`, the prompt above, 8 chunks of the three sites (Canjeero ingredients and infobox,
the Utazi and Paprika ingredient pages, the Self-rising Flour recipe, a RecipeRadar hummus, an EatFresh
lentil soup's diet line and ingredients): **51 nodes and 39 edges kept**. What it showed:

- **Kept well:** ingredient lists with quantities (`Wasabi Avocado Hummus -USES-> tahini {5 1⁄2
  Tablespoons}`), equipment, EatFresh diets (`-SUITS_DIET-> vegan`), the facts the multi-hop questions need:
  `utazi {scientific_name: Gongronema latifolium, alias arokeke}` and `paprika -ORIGINATES_IN-> Hungary`.
- **Caught by the validator:** invented recipes on an ingredient page ("Chicken Paprikash"), wrong edge
  directions (`PRODUCES` from an ingredient to the recipe), an invented edge type (`USE_TECHNIQUE`), edges
  to nodes the model never listed, quantities written on the ingredient node (dropped there, kept on the
  edge).
- **Before the fixes above,** the first two versions of the prompt and validator lost the Utazi and
  Paprika nodes whole (a property with no quote, a description next to the fields) and with them every
  edge: exactly the multi-hop facts. That is why a bad detail now drops only itself.
- **Still weak, for Task 8:** results vary between runs. For the Canjeero infobox (`Cuisine | Somali`)
  one run gave `-FROM_REGION-> Somali` (the adjective, not the country: entity resolution maps it, Task 9),
  the others no region at all; the Self-rising Flour recipe once came back as `MADE_FROM` edges from the
  recipe (rejected, so its baking powder was lost).
- **Time:** 3–60 s per chunk (long ingredient lists are slow: every edge is written out with its quote).
  The current pages have about 7,000 chunks in the `sections` scheme (Wikibooks 3,010, EatFresh 2,748,
  RecipeRadar 1,200), which would take more than a day on one local model. Task 8 therefore skips chunks
  with nothing for the graph (navigation, references, category lists) and extracts only from `sections`.
- **Full run (Task 8):** 4,698 chunks, 6,619 nodes and 23,866 edges; the trial's slips showed up at scale
  as ingredient lines shifted by one, now caught by a check (the quote must name the ingredient). Numbers
  and the state of each path below: README, "Phase 2: graph extraction".

## The multi-hop questions of the evaluation, as paths

Every multi-hop question of [`eval/questions.json`](../eval/questions.json) is one or two hops in this
ontology:

| Question | Path |
|---|---|
| h01 Canjeero: baking powder in its special flour | Canjeero -USES-> self-rising flour <-PRODUCES- Self-rising Flour (recipe) -USES-> baking powder {1½ tsp} |
| h02 African Salad II: scientific name of the plant | African Salad II -USES-> utazi {scientific_name} |
| h03 Basic Chai: two varieties of the bark spice | Basic Chai -USES-> cinnamon <-VARIANT_OF- Ceylon cinnamon, cassia |
| h04 Baba Ganoush: country of the red spice | Baba Ganoush -USES-> paprika -ORIGINATES_IN-> Hungary |
| h05 8 Desserts in 1 Pan: spices of the blend | 8 Desserts in 1 Pan -USES-> mixed spice -MADE_FROM-> allspice, cinnamon, nutmeg |
| h06 Atama Soup: scientific name of the palm fruit | Atama Soup -USES-> palm fruit {scientific_name} |
| h07 Apple Pie I: apples in the linked recipe | Apple Pie I -LINKS_TO-> Apple Pie II -USES-> McIntosh apple {4} |
| h08 Artichoke Dip: bacteria of the dairy product | Artichoke Dip with Parmesan -USES-> sour cream {description: cream fermented with lactic-acid bacteria} |
