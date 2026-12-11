# Gouache cohesion QA

Every visual change to the gouache theme goes through `tools/hdart/qa/qa.py`:

1. `qa.py render OUT` renders the same seeded continent in the real game, with four towns and a test set of roads, a
   railroad, mines, fortresses and irrigation.
2. `qa.py score OUT` measures it: terrain readability, how much the tile grid shows, how well every kind of picture
   blends into the land (colour strength, detail, a hard ring at its edge) and palette unity, and writes contact sheets
   of the worst cases of each kind.
3. `qa.py compare baseline OUT` shows the change in every score and the two maps side by side; a change that makes any
   score clearly worse is not kept.
4. `qa.py judge OUT` asks an independent vision model to review the map against the cohesion rubric.

`baseline/` holds the scores and the map of the version the user last approved; it moves only when the user approves a
new one.
