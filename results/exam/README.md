# The one-time exam

Run once, after training was done and the keep-or-drop rule was written (results/pass_rule.md). Nothing was changed after seeing these.

## Fresh SymPy: 60 fixes and 14 refactors never used before

| | fixes proven (of 60) | refactors flagged (of 14) |
|---|---|---|
| Asta's search alone | 29 | 1 |
| untrained Qwen3-4B, its own scripts | 7 | 0 |
| trained Qwen3-4B, its own scripts | 10 | 0 |
| search + untrained model | 31 | 1 |
| search + trained model | 32 | 1 |

The flagged refactor, a32c961b "refactor _pivot", is a real bug: it leaves `@staticmethod` on `_pivot` but the new body uses `self`, so SymPy's own `test_pivot` dies with NameError. Read by hand against the diff.
