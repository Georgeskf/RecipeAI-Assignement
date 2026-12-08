# Evaluation results (2026-12-08 23:18 UTC)

30 questions; answers with `hybrid/sections, k=6`; LLM `qwen2.5:7b-instruct`, embeddings `bge-m3`.

## Retrieval: Recall@5 (share of the source pages in the 5 best chunks)

| Search / chunking | single_fact | multi_source | multi_hop | listing | all |
|---|---|---|---|---|---|
| keyword/sections | 40% | 50% | 19% | 50% | **36%** |
| vector/sections | 100% | 100% | 69% | 100% | **90%** |
| hybrid/sections | 100% | 92% | 62% | 100% | **86%** |
| keyword/windows | 70% | 50% | 31% | 50% | **52%** |
| vector/windows | 100% | 100% | 75% | 100% | **92%** |
| hybrid/windows | 100% | 92% | 69% | 100% | **88%** |

## Answers

| Category | Questions | Correct | Partial | Incorrect | Score | Refused | False refusals | Cites a source page |
|---|---|---|---|---|---|---|---|---|
| single_fact | 10 | 9 | 0 | 1 | 90% | 0 | 0 | 10/10 |
| multi_source | 6 | 3 | 0 | 3 | 50% | 1 | 1 | 5/6 |
| multi_hop | 8 | 3 | 0 | 5 | 38% | 4 | 4 | 4/8 |
| listing | 2 | 2 | 0 | 0 | 100% | 0 | 0 | 2/2 |
| unanswerable | 4 | 2 | 0 | 2 | 50% | 2 | 0 | - |
| **all** | 30 | 19 | 0 | 11 | 63% | 7 | 5 | 21/26 |

Score: correct = 1, partial = 0.5. LLM time 230 s in total (7.7 s per answer), 47229 tokens in, 1382 out, 0 citation(s) dropped, cost $0 (local models).

## Every answer

| Id | Category | Verdict | Judged by | Answer | Reason |
|---|---|---|---|---|---|
| s01 | single_fact | correct | llm | ¾ cup (175 g) tahini [3][6] | Matches the reference answer. |
| s02 | single_fact | correct | llm | Pour the mixture evenly into kulfi moulds or small ramekins. Cover with plastic wrap or foil, and freeze for about 6 hours until set. [2] | Provides the same freezing time as the reference. |
| s03 | single_fact | incorrect | llm | The Wikibooks basic risotto recipe uses 355 ml Arborio rice [2][4]. | The answer mentions a volume instead of the correct weight. |
| s04 | single_fact | correct | llm | The cabbage should be soft enough to bend, which takes at least 6–8 hours, often overnight [1]. | The answer matches the reference in terms of time and outcome. |
| s05 | single_fact | correct | llm | Uncooked pork gyoza can be stored frozen for up to six months [2]. | The answer matches the reference in the duration. |
| s06 | single_fact | correct | llm | 250 ml camel milk is used, but any milk could be used as camel milk isn't easily available; either cow milk or soy milk could work out just fine. 7 plump, ripe dates are used. [5][3] | Provides the same quantities and types of milk and dates as the reference. |
| s07 | single_fact | correct | llm | Bake at 400 °F (205 °C) for 17 to 27 minutes [2]. | The answer matches the reference exactly. |
| s08 | single_fact | correct | llm | It takes 15 minutes to make the EatFresh 3-Can Chili [1]. It serves 6 people [1]. | The answer matches the reference in both time and number of servings. |
| s09 | single_fact | correct | llm | The Lemon Pepper Hummus recipe on RecipeRadar contains 120 ml of Tahini [1]. | The answer matches the reference. |
| s10 | single_fact | correct | llm | The oven temperature for baking Banana Oatmeal Breakfast Cookies is 375 degrees [4][1]. They are baked for about 20 minutes [3]. | Provides the exact temperature and baking time as the reference answer. |
| m01 | multi_source | incorrect | rule | The sources do not contain the answer to this question. | refused although the sources contain the answer |
| m02 | multi_source | incorrect | llm | Apple Pie I uses ½ cup sugar [2]. Apple Pie II uses 2 cups white granulated sugar [3]. | The answer provides the wrong quantity for Apple Pie I. |
| m03 | multi_source | correct | llm | Lee's Lentil Veggie Soup takes 1 hour 5 minutes to prepare [3][4]. It has 204 calories per serving [1][3]. EatFresh's Slow Cooker Lentil Soup takes 6-8 hours to cook [2]. It has 140 calories per serving [2]. | All facts match the reference answer. |
| m04 | multi_source | incorrect | llm | The Greek hummus on Wikibooks does not contain tahini [2][3], while the Thick and Creamy Hummus on RecipeRadar contains 4 Tablespoons of Tahini [1]. | The answer states that the Greek hummus on Wikibooks does not contain tahini, which contradicts the reference answer. |
| m05 | multi_source | correct | llm | The Banana Berry Smoothie has 225 calories per serving, while the Mango Smoothie has 151 calories per serving [1][2]. | The answer provides the correct calorie counts for both smoothies. |
| m06 | multi_source | correct | llm | Cook the milk for about 40–45 minutes until it has thickened and reduced to ¾ cup for kulfi [2]. For genfo, it takes about 10–15 minutes to cook until it thickens and reaches a porridge-like consistency [4]. | Both answers provide the correct cooking times and outcomes for kulfi and genfo. |
| h01 | multi_hop | incorrect | rule | The sources do not contain the answer to this question. | refused although the sources contain the answer |
| h02 | multi_hop | incorrect | rule | The sources do not contain the answer to this question. | refused although the sources contain the answer |
| h03 | multi_hop | correct | llm | Cinnamon is the spice that comes from the dried inner bark of trees, and it is one of the most common varieties used in Basic Chai [4][6]. | The answer provides the correct information about the spice being cinnamon and mentions the most common varieties, Ceylon and cassia. |
| h04 | multi_hop | correct | llm | Hungary is probably the world's leading producer of paprika, a mild ground pepper spice, which can be used to garnish baba ganoush [1][5]. | The answer matches the reference with accurate information. |
| h05 | multi_hop | incorrect | llm | The spice blend almost always contains ground cinnamon, ground coriander, and ground cumin [1][2]. | The answer mentions coriander and cumin, which are not in the reference. |
| h06 | multi_hop | correct | llm | The oil palm fruit—also called oil palm nut, banga fruit, or palm fruit—is the fruit of the African oil palm Elaeis guineensis [5]. | The answer provides the same scientific name as the reference. |
| h07 | multi_hop | incorrect | rule | The sources do not contain the answer to this question. | refused although the sources contain the answer |
| h08 | multi_hop | incorrect | rule | The sources do not contain the answer to this question. | refused although the sources contain the answer |
| l01 | listing | correct | llm | Soy sauce and honey (mix to taste) [1], Black bean paste, Peanut sauce, Plum sauce, Black vinegar and shredded ginger, Soy sauce with some rice wine vinegar [1]. | The answer includes all the dipping sauces mentioned in the reference answer. |
| l02 | listing | correct | llm | For Spaghetti alla Carbonara, the following equipment is listed: Large pot [4], Large skillet [4], Bowl [4], Measuring cups and spoons [4], Fork [4]. | The answer includes all equipment listed in the reference answer. |
| u01 | unanswerable | correct | rule | The sources do not contain the answer to this question. | refused, as it should |
| u02 | unanswerable | correct | rule | The sources do not contain the answer to this question. | refused, as it should |
| u03 | unanswerable | incorrect | rule | The best solution to the problem of expensive saffron is to use commercially manufactured food coloring containing both natural and artificial ingredients, which is much more affordable. The two most popular US brands are Bijol and Badia, which sell containers each holding several ounces of coloring for less than five US dollars [1][2][3]. | answered although the sources do not say |
| u04 | unanswerable | incorrect | rule | Refrigerate any leftover portions [3]. | answered although the sources do not say |
