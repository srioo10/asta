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

## Six sealed projects: 40 fixes and 19 refactors Asta had never been run on

Asta's search alone, per project:

| project | fixes proven | refactors flagged |
|---|---|---|
| werkzeug | 1 of 2 | 2 of 4 |
| xarray | 2 of 8 | 0 of 3 |
| astroid | 1 of 7 | 0 of 1 |
| sphinx | 1 of 7 | 0 of 4 |
| pylint | 0 of 8 | 0 of 3 |
| sqlalchemy | 0 of 8 | 0 of 4 |
| total | 5 of 40 | 2 of 19 |

Both refactor flags are false alarms, read by hand: b71ddc61 compares the order of a set of file paths, and 02f70532 compares the `mimetype` descriptor itself (property became cached_property), not anything a user sees. They stay in the score. In 23 of the 40 fixes none of the project's tests reached the changed function, which is most of the misses.

With the models, same six projects:

| | fixes proven (of 40) | refactors flagged (of 19) |
|---|---|---|
| search alone | 5 | 2 |
| untrained model, its own scripts | 2 | 1 |
| trained model, its own scripts | 2 | 1 |
| search + untrained model | 6 | 3 |
| search + trained model | 6 | 4 |

New flags, read by hand: 2907dede (untrained) is a real change, `OrderingList()` with no arguments now raises TypeError. b2aa0e25 (trained, through the search) compares the internals of an `index_property` object, a false alarm. 308472e2 (trained) now yields a NamedTuple instead of a plain tuple; they compare equal, so only the repr differs, a false alarm. On these projects training didn't help and cost two false alarms.
