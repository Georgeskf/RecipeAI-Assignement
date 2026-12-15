# Hand check of the comparison (Task 12)

The 11 questions where the four systems got different verdicts (see "Where the systems disagree" in
[comparison.md](comparison.md)) were read again by hand: 44 answers. The judge's grade was kept for 40;
4 were too lenient, never too strict.

| Id | System | Judge | By hand | Why |
|---|---|---|---|---|
| m03 | RAG | correct | partial | EatFresh's Lentil Soup taken from another recipe (Slow Cooker Lentil Soup: 6–8 h, 140 kcal); Lee's soup is right |
| h03 | RAG | correct | partial | names cinnamon but not its two most common varieties, which is what the question asks |
| m04 | RAG + rerank | correct | partial | "the Greek hummus does not specify the amount of tahini": the page says ¾ cup (175 g); the RecipeRadar half is right |
| m04 | GraphRAG + rerank | correct | partial | "2 tablespoons or more, to taste" for the Greek hummus (that is another recipe); it is ¾ cup |

Scores after the hand check (correct = 1, partial = 0.5, 30 questions):

| | RAG | RAG + rerank | GraphRAG | GraphRAG + rerank |
|---|---|---|---|---|
| Judge | 63% | 80% | 80% | 87% |
| After the hand check | **60%** | **78%** | **80%** | **85%** |
| multi-hop (8), after the hand check | 31% | 50% | 88% | 88% |

The order of the four systems is the same. The 19 questions where all four agree were not read again (the
Task 6 hand check found the judge right on 8 of 10).
