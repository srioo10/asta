# Asta's own model, second round

Written 2026-12-24, before any of it ran.

The first round learned from small planted bugs, and only from the ones it could already show. It got better at those and not at anything else: 79 to 76 of 239 on planted bugs in projects it hadn't seen. This round changes both things.

- **Real bugs.** 566 fixes from 23 projects, each played backwards, so the old side is the fixed code and the new side has the bug.
- **Answers it couldn't have found itself.** Every fix came with a test that fails on the bug. Asta cuts that test into small scripts and keeps the ones that really show the bug on both versions. The model learns to write those from the diff alone. It never sees the test: the prompt is made from the code and the tests as they were before the fix.

**How it learns, fixed before the run:** first from the proven scripts and from its own tries that showed a bug, on the 18 projects that aren't held out. Then it practises on those same bugs, with a reward for scripts that really show one. The model after practice is the one that gets judged. The one before practice isn't tried on the held-out projects, so there's no picking the better of two.

**Held out, picked before anything ran:** pint, scrapy, markdown, responses and anyio, 135 fixes and 16 refactors. Nothing learns from them. The projects of all exams stay out too.

**When it counts as better, on the held-out projects.** Trained and untrained model, 4 answers each, same scoring code, no search on top:
1. The trained one shows the bug in at least 1.5 times as many fixes, and in at least 10 more.
2. It flags at most 1 more refactor.

If it passes, both run once on the 50 bugs and 54 refactors of exams 3 and 4, with the search on top. Those were read by hand for the hosted model, but no model of Asta's own has seen them. The goal there: 5 more bugs than the search alone, at most 2 more refactors flagged.
If it misses, the numbers go in here and the search stays without it.

## How it went, 2026-12-27

**It passed.** On the held-out projects the trained model shows the bug in 24 of 135 fixes, the untrained one in 12. That's twice as many (needed 1.5 times) and 12 more (needed 10). It flags 1 of 12 refactors, the untrained one 0, and 1 more was allowed. 12 of the 16 held-out refactors got a score.

**Then it missed the goal.** Exams 3 and 4, once, with the search on top. All 104 cases ran:

| | Bugs shown, of 50 | Refactors flagged, of 54 |
|---|---|---|
| Search alone | 14 | 11 |
| Untrained model + search | 15 | 11 |
| Trained model + search | 16 | 11 |

Two more bugs than the search alone, and the goal was five. The refactors were fine, none more. The untrained model gets one of those two extra bugs as well, so the training is worth one bug here. Without the search the trained model shows 5 of the 50 and the untrained one 2. All but one of the 5 are bugs the search finds anyway.

So it did learn something, and not enough to matter: the search stays without it.
