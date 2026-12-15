# RAG vs GraphRAG (2026-12-15 20:48 UTC)

30 questions (eval/questions.json), each answered by every system through the answer job and graded by the same LLM judge. LLM `qwen2.5:7b-instruct`, embeddings `bge-m3`, re-ranker `Xenova/ms-marco-MiniLM-L-6-v2` (best 30 hybrid chunks re-ordered), chunks `sections, k=6`.

## Answers: score per category (correct = 1, partial = 0.5)

| Category | Questions | RAG | RAG + rerank | GraphRAG | GraphRAG + rerank |
|---|---|---|---|---|---|
| single_fact | 10 | 90% (9+0½) | 100% (10+0½) | 100% (10+0½) | 90% (9+0½) |
| multi_source | 6 | 50% (3+0½) | 100% (6+0½) | 50% (3+0½) | 100% (6+0½) |
| multi_hop | 8 | 38% (3+0½) | 50% (3+2½) | 88% (7+0½) | 88% (7+0½) |
| listing | 2 | 100% (2+0½) | 100% (2+0½) | 100% (2+0½) | 100% (2+0½) |
| unanswerable | 4 | 50% (2+0½) | 50% (2+0½) | 50% (2+0½) | 50% (2+0½) |
| **all** | 30 | 63% (19+0½) | 80% (23+2½) | 80% (24+0½) | 87% (26+0½) |

## Behaviour and cost

| | RAG | RAG + rerank | GraphRAG | GraphRAG + rerank |
|---|---|---|---|---|
| Source pages given to the LLM (recall) | 88% | 96% | 98% | 100% |
| Answers citing a source page | 21/26 | 23/26 | 22/26 | 23/26 |
| Refused (of 30) | 7 | 4 | 4 | 3 |
| False refusals (of 26 answerable) | 5 | 2 | 2 | 1 |
| Unanswerable refused (of 4) | 2 | 2 | 2 | 2 |
| LLM time per answer | 7.7 s | 6.5 s | 10.2 s | 8.5 s |
| Tokens in / out per answer | 1574 / 46 | 1238 / 48 | 3244 / 53 | 2993 / 49 |
| Citations removed by the check | 0 | 2 | 0 | 0 |

## Retrieval: Recall@5

| Search / chunking | single_fact | multi_source | multi_hop | listing | all |
|---|---|---|---|---|---|
| keyword/sections | 40% | 50% | 19% | 50% | **36%** |
| vector/sections | 100% | 100% | 69% | 100% | **90%** |
| hybrid/sections | 100% | 92% | 62% | 100% | **86%** |
| hybrid+rerank/sections | 100% | 100% | 81% | 100% | **94%** |
| keyword/windows | 70% | 50% | 31% | 50% | **52%** |
| vector/windows | 100% | 100% | 75% | 100% | **92%** |
| hybrid/windows | 100% | 92% | 69% | 100% | **88%** |
| hybrid+rerank/windows | 100% | 100% | 88% | 100% | **96%** |

## Every question

✓ correct, ½ partial, ✗ incorrect; R = refused.

| Id | Category | RAG | RAG + rerank | GraphRAG | GraphRAG + rerank |
|---|---|---|---|---|---|
| s01 | single_fact | ✓ | ✓ | ✓ | ✓ |
| s02 | single_fact | ✓ | ✓ | ✓ | ✓ |
| s03 | single_fact | ✗ | ✓ | ✓ | ✗ |
| s04 | single_fact | ✓ | ✓ | ✓ | ✓ |
| s05 | single_fact | ✓ | ✓ | ✓ | ✓ |
| s06 | single_fact | ✓ | ✓ | ✓ | ✓ |
| s07 | single_fact | ✓ | ✓ | ✓ | ✓ |
| s08 | single_fact | ✓ | ✓ | ✓ | ✓ |
| s09 | single_fact | ✓ | ✓ | ✓ | ✓ |
| s10 | single_fact | ✓ | ✓ | ✓ | ✓ |
| m01 | multi_source | ✗ R | ✓ | ✗ | ✓ |
| m02 | multi_source | ✗ | ✓ | ✓ | ✓ |
| m03 | multi_source | ✓ | ✓ | ✗ R | ✓ |
| m04 | multi_source | ✗ | ✓ | ✗ | ✓ |
| m05 | multi_source | ✓ | ✓ | ✓ | ✓ |
| m06 | multi_source | ✓ | ✓ | ✓ | ✓ |
| h01 | multi_hop | ✗ R | ✗ R | ✗ R | ✗ R |
| h02 | multi_hop | ✗ R | ✓ | ✓ | ✓ |
| h03 | multi_hop | ✓ | ½ | ✓ | ✓ |
| h04 | multi_hop | ✓ | ✓ | ✓ | ✓ |
| h05 | multi_hop | ✗ | ½ | ✓ | ✓ |
| h06 | multi_hop | ✓ | ✗ R | ✓ | ✓ |
| h07 | multi_hop | ✗ R | ✗ | ✓ | ✓ |
| h08 | multi_hop | ✗ R | ✓ | ✓ | ✓ |
| l01 | listing | ✓ | ✓ | ✓ | ✓ |
| l02 | listing | ✓ | ✓ | ✓ | ✓ |
| u01 | unanswerable | ✓ R | ✓ R | ✓ R | ✓ R |
| u02 | unanswerable | ✓ R | ✓ R | ✓ R | ✓ R |
| u03 | unanswerable | ✗ | ✗ | ✗ | ✗ |
| u04 | unanswerable | ✗ | ✗ | ✗ | ✗ |

## Where the systems disagree

**s03** How much rice does the Wikibooks basic risotto recipe use?  
*Reference:* 400 g (14 oz) of risotto rice.

- RAG — ✗ The Wikibooks basic risotto recipe uses 355 ml Arborio rice [2][4].
- RAG + rerank — ✓ The Wikibooks basic risotto recipe uses 400 g (14 oz) risotto rice [2][4].
- GraphRAG — ✓ The Basic Risotto recipe uses 400 g (14 oz) risotto rice [32].
- GraphRAG + rerank — ✗ The Basic Risotto recipe uses 355 ml Arborio Rice [1][32].

**m01** How much tahini do the Wikibooks Greek hummus and the Wikibooks baba ganoush recipes each use?  
*Reference:* Hummus (Greek) uses ¾ cup (175 g) of tahini; baba ganoush uses 2 tablespoons of raw tahini.

- RAG — ✗ (refused)
- RAG + rerank — ✓ The Wikibooks Greek hummus recipe uses ¾ cup (175 g) of tahini [2]. The Wikibooks baba ganoush recipe uses 2 tablespoons of raw tahini [1].
- GraphRAG — ✗ The Wikibooks Greek hummus recipe uses 3 tablespoons tahini [7][21], while the Wikibooks baba ganoush recipe uses 2 tablespoons tahini [1][21].
- GraphRAG + rerank — ✓ The Wikibooks Greek hummus recipe uses ¾ cup (175 g) tahini [2], while the Wikibooks baba ganoush recipe uses 2 tablespoons raw tahini [1][2].

**m02** How much sugar goes into the filling of Apple Pie I and of Apple Pie II?  
*Reference:* Apple Pie I: its ingredient list says 2½ cups of sugar (plus extra for sprinkling) but its method mixes the apples with ½ cup, so either figure from the page is right; Apple Pie II uses 2 cups of white granulated sugar.

- RAG — ✗ Apple Pie I uses ½ cup sugar [2]. Apple Pie II uses 2 cups white granulated sugar [3].
- RAG + rerank — ✓ Apple Pie I uses 2½ cups of sugar [2], while Apple Pie II uses 2 cups of white granulated sugar [1].
- GraphRAG — ✓ Apple Pie I uses 2½ cups sugar [28], while Apple Pie II uses 2 cups white granulated sugar [3].
- GraphRAG + rerank — ✓ Apple Pie I uses 2½ cups sugar, and Apple Pie II uses 2 cups white granulated sugar. [2][3][41][42]

**m03** Compare EatFresh's Lentil Soup and Lee's Lentil Veggie Soup: how long does each take and how many calories per serving?  
*Reference:* Lentil Soup: ready in 25 minutes, 127 calories per serving. Lee's Lentil Veggie Soup: ready in 1 hour 5 minutes, 204 calories per serving.

- RAG — ✓ Lee's Lentil Veggie Soup takes 1 hour 5 minutes to prepare [3][4]. It has 204 calories per serving [1][3]. EatFresh's Slow Cooker Lentil Soup takes 6-8 hours to cook [2]. It has 140 calories per serving [2].
- RAG + rerank — ✓ Lee's Lentil Veggie Soup takes 1 hour 5 minutes to prepare and has 204 calories per serving [1][2][6]. EatFresh's Lentil Soup takes 25 minutes to prepare and has 127 calories per serving [3].
- GraphRAG — ✗ (refused)
- GraphRAG + rerank — ✓ Lee's Lentil Veggie Soup takes 1 hour 5 minutes and has 204 calories per serving [41]. Lentil Soup takes 25 minutes and has 127 calories per serving [43].

**m04** How much tahini is in the Wikibooks Greek hummus compared with the Thick and Creamy Hummus on RecipeRadar?  
*Reference:* The Wikibooks Greek hummus uses ¾ cup (175 g); Thick and Creamy Hummus uses 4 tablespoons.

- RAG — ✗ The Greek hummus on Wikibooks does not contain tahini [2][3], while the Thick and Creamy Hummus on RecipeRadar contains 4 Tablespoons of Tahini [1].
- RAG + rerank — ✓ The Thick and Creamy Hummus on RecipeRadar calls for 4 Tablespoons of Tahini [1], while the Greek hummus in Wikibooks does not specify the amount of Tahini [4].
- GraphRAG — ✗ The Thick and Creamy Hummus uses 4 Tablespoons Tahini [1], while the Greek Hummus uses 3 cups Chickpeas, which implies about 24 Tablespoons of Tahini [10][21].
- GraphRAG + rerank — ✓ The Thick and Creamy Hummus uses 4 Tablespoons Tahini [1], while the Greek hummus uses 2 Tablespoons Tahini or more, to taste [8].

**h02** African Salad II (abacha) uses fresh leaves of a Nigerian plant. What is that plant's scientific name?  
*Reference:* The leaves are utazi; utazi's scientific name is Gongronema latifolium.

- RAG — ✗ (refused)
- RAG + rerank — ✓ The Nigerian plant's scientific name is Gongronema latifolium [3][5].
- GraphRAG — ✓ The plant is utazi, and its scientific name is Gongronema latifolium [30].
- GraphRAG + rerank — ✓ The plant's scientific name is Gongronema latifolium [30].

**h03** Basic Chai uses a spice that comes from the dried inner bark of trees. Which two varieties of that spice are the most common?  
*Reference:* The spice is cinnamon; Ceylon and cassia cinnamon are the most common varieties.

- RAG — ✓ Cinnamon is the spice that comes from the dried inner bark of trees, and it is one of the most common varieties used in Basic Chai [4][6].
- RAG + rerank — ½ Cinnamon is a spice obtained from the dried inner bark of various related trees native to Asia. [1] Cinnamon is one of the spices used in Basic Chai. [2][3][6]
- GraphRAG — ✓ Basic Chai uses cinnamon [11][20][30]. The most common varieties are Ceylon and cassia cinnamons [30][20].
- GraphRAG + rerank — ✓ Basic Chai uses cinnamon, which comes from the dried inner bark of trees. Ceylon and cassia cinnamons are the most common [20][30].

**h05** The 8 Desserts in 1 Pan recipe uses a spice blend. Which three spices does that blend almost always contain?  
*Reference:* The blend is mixed spice; it almost always contains allspice, cinnamon and nutmeg.

- RAG — ✗ The spice blend almost always contains ground cinnamon, ground coriander, and ground cumin [1][2].
- RAG + rerank — ½ The spice blend almost always contains ground cinnamon [2][4].
- GraphRAG — ✓ The mixed spice blend almost always contains allspice, cinnamon, and nutmeg [28][31][32][33].
- GraphRAG + rerank — ✓ The mixed spice blend almost always contains allspice, cinnamon, and nutmeg [28][31][32][33].

**h06** Atama soup is made with a palm fruit. What is the scientific name of the palm that this fruit comes from?  
*Reference:* Atama soup uses (mudu) palm fruit, the fruit of the African oil palm, Elaeis guineensis.

- RAG — ✓ The oil palm fruit—also called oil palm nut, banga fruit, or palm fruit—is the fruit of the African oil palm Elaeis guineensis [5].
- RAG + rerank — ✗ (refused)
- GraphRAG — ✓ The Atama soup uses mudu palm fruits [2], which come from the African oil palm Elaeis guineensis [6][23].
- GraphRAG + rerank — ✓ The Atama soup uses mudu palm fruits [2], which come from the African oil palm Elaeis guineensis [6][23].

**h07** The Apple Pie I page links to another apple pie recipe. How many apples, and of which variety, does that other recipe use?  
*Reference:* The other recipe is Apple Pie II; it uses 4 McIntosh apples.

- RAG — ✗ (refused)
- RAG + rerank — ✗ Apple Pie II uses 2 store-bought pie crusts instead of making the dough from scratch [5][6]. Refused: false
- GraphRAG — ✓ Apple Pie II uses 4 McIntosh apples [26].
- GraphRAG + rerank — ✓ The other recipe, Apple Pie II, uses 4 McIntosh apples [26].

**h08** Artichoke Dip with Parmesan contains a fermented dairy product. What kind of bacteria is that product fermented with?  
*Reference:* It contains sour cream, which is cream fermented with lactic-acid bacteria.

- RAG — ✗ (refused)
- RAG + rerank — ✓ Sour cream is fermented with lactic-acid bacteria [6].
- GraphRAG — ✓ Artichoke Dip with Parmesan uses sour cream, which is fermented with lactic-acid bacteria [8].
- GraphRAG + rerank — ✓ Artichoke Dip with Parmesan contains sour cream, which is fermented with lactic-acid bacteria [8].

