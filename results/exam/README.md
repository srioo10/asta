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

## GPT-6 Luna on what Asta missed

Luna got one reply per function (Qwen got four), with the same prompt Qwen got, only on the fix commits that the search plus the trained model left unproven: 28 SymPy commits and 34 from the six projects. Its scripts were scored by the same Kaggle job, with the search carrying on from them.

| | SymPy (of 60) | six projects (of 40) |
|---|---|---|
| search + trained model | 32 | 6 |
| + Luna, by the rule | 40 | 13 |
| + Luna, only the ones I'd call clearly real | 37 | 11 |

Read by hand. Clear: a05b0f13 (subs recursion), df65e155 (Equivalent drops a term), ad0c4cfb (function_range goes to floats), ed59bde0, f6929b52, cad3c43f (sphinx TextWrapper hangs), cf2984c3 (ExcludeConstraint loses info), c5215b8e (drop_sel crash on repeated labels), 4eba519b (integrate of booleans gives 0.5, should be 1), bb807eff (astroid inference error). Weak or doubtful: 0eb43346 (the buggy side says an empty Sum is zero, which is arguably right), ee699d48 (only left unsimplified), bc771c73 (odd dontcare input), 70a5254c (only the dtype differs), 0cc44c22 (calls a keyword the fix added).

## Re-run on 22 December (not an exam)

`sealed_search_rerun.json` is the search at commit 119f45e on the same six projects: 9 of 40 fixes, 4 of 19 refactors. New fixes, read by hand: cad3c43f (hang) and 5b22bc1f (pylint `--jobs=0`) are real. 0dcfa5e9 (other helper functions returned) and 09e9906a (a private function called or not) only show internals. New refactor flags: 0a4b378b is also only "called or not", a1639a7c returns a dict with fewer keys. Differences like the three internal ones are now marked minor.
