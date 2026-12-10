# Hand check of the LLM judge

10 answers that the LLM judge graded, read again by a person. Fill in the last column (correct / partial / incorrect); the agreement rate goes into the report.

| Id | Question | Reference | Answer | Judge | By hand |
|---|---|---|---|---|---|
| s01 | How much tahini goes into the Greek hummus recipe? | ¾ cup (175 g) of tahini. | ¾ cup (175 g) tahini [3][6] | correct | correct |
| m02 | How much sugar goes into the filling of Apple Pie I and of Apple Pie II? | Apple Pie I: its ingredient list says 2½ cups of sugar (plus extra for sprinkling) but its method mixes the apples with ½ cup, so either figure from the page is right; Apple Pie II uses 2 cups of white granulated sugar. | Apple Pie I uses ½ cup sugar [2]. Apple Pie II uses 2 cups white granulated sugar [3]. | incorrect | correct |
| h03 | Basic Chai uses a spice that comes from the dried inner bark of trees. Which two varieties of that spice are the most common? | The spice is cinnamon; Ceylon and cassia cinnamon are the most common varieties. | Cinnamon is the spice that comes from the dried inner bark of trees, and it is one of the most common varieties used in Basic Chai [4][6]. | correct | partial |
| l01 | Which dipping sauces are suggested for pork gyoza? | Soy sauce and honey; black bean paste; peanut sauce; plum sauce; black vinegar and shredded ginger; soy sauce with some rice wine vinegar. | Soy sauce and honey (mix to taste) [1], Black bean paste, Peanut sauce, Plum sauce, Black vinegar and shredded ginger, Soy sauce with some rice wine vinegar [1]. | correct | correct |
| s02 | How long is kulfi frozen until it is set? | About 6 hours. | Pour the mixture evenly into kulfi moulds or small ramekins. Cover with plastic wrap or foil, and freeze for about 6 hours until set. [2] | correct | correct |
| s03 | How much rice does the Wikibooks basic risotto recipe use? | 400 g (14 oz) of risotto rice. | The Wikibooks basic risotto recipe uses 355 ml Arborio rice [2][4]. | incorrect | incorrect |
| s04 | When making cabbage kimchi, how long should the cabbage sit in the salted water? | At least 6–8 hours (overnight is great), until the cabbage is soft enough to bend. | The cabbage should be soft enough to bend, which takes at least 6–8 hours, often overnight [1]. | correct | correct |
| s05 | How long can uncooked pork gyoza be stored in the freezer? | Up to six months. | Uncooked pork gyoza can be stored frozen for up to six months [2]. | correct | correct |
| s06 | What kind of milk and how many dates are used in Hlib Tmer, the Algerian date milk? | 250 ml of camel milk and 7 plump, ripe dates (cow or soy milk also work). | 250 ml camel milk is used, but any milk could be used as camel milk isn't easily available; either cow milk or soy milk could work out just fine. 7 plump, ripe dates are used. [5][3] | correct | correct |
| s07 | At what temperature and for how long is Focaccia II baked? | At 400 °F (205 °C) for 17 to 27 minutes, until just golden. | Bake at 400 °F (205 °C) for 17 to 27 minutes [2]. | correct | correct |

## Result

The judge agrees with the hand grade on **8 of 10** answers (80%).

- **m02** (judge too strict): the Apple Pie I page contradicts itself (ingredient list 2½ cups, method ½ cup).
  The answer's ½ cup is on the page and the reference accepts it, but the judge still marked it wrong.
- **h03** (judge too lenient): the answer finds the spice (cinnamon) but does not name the two varieties
  (Ceylon and cassia), so it is partial at most; the judge marked it correct.
- **s03** (agree, incorrect): the answer took "355 ml Arborio rice" from a RecipeRadar recipe and gave it as
  the Wikibooks figure (400 g). Both pages were cited, so the citation check could not catch it.

