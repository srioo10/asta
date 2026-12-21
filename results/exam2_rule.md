# Second exam: the rule, written before running it

Written 2026-12-22, before Asta or any model saw one of these changes.

**What is tested.** `results/wild_exam2.json`: 36 real bugs (a fix turned backwards) and 15 refactors from attrs, marshmallow, click,
networkx and packaging, picked on 2026-12-21 by `wild.py` without running Asta. A bug stays in only if the fix's own test fails before the fix
and passes after it on this machine (`wild.py here`), checked before Asta runs. All 36 passed that check (`results/wild_exam2_here.json`).

**Asta** is the search plus the new reviewer with Gemini 4 Hydrogen (high), 30 seconds of search per function, up to 3 rounds. It gets the change
and the project as it was before the fix. It never gets the commit title, the fix or its tests. Answers where Gemini used a tool are thrown away.

**A bug is caught** when Asta says BUG and either a script shows a steady difference that is the one the fix is about, or its reason names the
same defect as the fix. I read every one of them next to the real fix. "BUG" with a wrong reason counts as missed.

**A false alarm** is a refactor where Asta says BUG, unless reading it shows a real break that the project hadn't noticed.

**Goal:** at least 90% of the bugs caught, and no more than 2 false alarms.

It runs once. If it fails, the number stands and any later run on these cases is called practice. CodeRabbit gets the same cases, with the same
rule for a catch, as far as its free limits allow.

Possible bias, known up front: Gemini may have seen these projects' code in training, fixes included. The newest cases are the safest from that,
so results are also split by date.

The version tested is the commit that adds this file. It was tuned on 23 other cases from rich, dask and pygments, where it ended at
16 of 17 bugs and no false alarm in 5 refactors (an 18th bug never got an answer from the model). `wild.py review` runs it, 4 cases at a time.
