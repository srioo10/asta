# When the trained model counts as better

Written down before seeing the trained model's scores (asta-score-1).

Both models are scored by the same code: asta-score-1 for the trained one, asta-score-first rerun for the untrained one.
Each gets 4 tries per task.

The trained model is kept only if, on the real SymPy practice fixes, it shows more real bugs than the untrained model,
counted as commits where at least one of its scripts proves the bug, and it doesn't flag more of the SymPy practice refactors.

The held-out planted bugs from other libraries are reported too, but they don't decide it.
Practice SymPy is never used for training. The final sealed test (fresh SymPy and the six sealed projects) is run once, after this.

## Result (2026-12-21, 08:38)

Same scoring code for both, 4 tries per task, 60 real SymPy practice fixes and 30 refactors:

| | untrained Qwen3-4B | after warm-up + RL |
|---|---|---|
| fixes shown by its own scripts | 6 commits (8 functions) | 13 commits (17 functions) |
| with Asta's search on top | 20 commits | 25 commits |
| refactors flagged by its own scripts | 0 | 1 |
| refactors flagged with the search | 2 | 2 |
| held-out planted bugs, any of 4 | 79 of 239 | 76 of 239 |

By the rule above it fails: it flags one more refactor. That refactor (91a541a5, parse_latex) does change behaviour, `backend='Lark'` used to work and now raises, and the search flags it for both models, but the rule was written first and it stands. Both models go into the one-time exam and are reported side by side.
