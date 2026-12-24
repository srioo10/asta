# Earlier results

These are from before the reviewer existed, when a model only wrote extra tests.

## Practice

There are two practice sets of 60 SymPy fixes each. On the dev set, used to compare the trained and untrained model:

| | fixes proven (of 60) |
|---|---|
| search alone | 33 |
| untrained Qwen3-4B, its own scripts | 6 |
| trained Qwen3-4B, its own scripts | 13 |

On the other set, used to see how far big models get on what the search leaves:

| | fixes proven (of 60) |
|---|---|
| search alone | 25 |
| + DeepSeek V4.1 Flash, then GPT-6 Luna, on the rest | 53 by the rule, 47 that I'd call clearly real |

The trained model failed the keep rule I wrote before seeing its scores. It flagged one practice refactor that the untrained model didn't. That refactor does change behaviour (`parse_latex(..., backend='Lark')` stopped working), but the rule stands.

## Exam: 60 fresh SymPy fixes, 14 refactors

| | fixes proven (of 60) | refactors flagged (of 14) |
|---|---|---|
| search alone | 29 | 1 |
| untrained model alone | 7 | 0 |
| trained model alone | 10 | 0 |
| search + untrained model | 31 | 1 |
| search + trained model | 32 | 1 |

The flagged refactor (a32c961b, "refactor _pivot") is a real bug. It keeps `@staticmethod` on a method whose new body uses `self`, so SymPy's own test crashes.

## Exam: six projects Asta had never been run on

There were 40 fixes and 19 refactors from sqlalchemy, xarray, sphinx, astroid, pylint and werkzeug.

| | fixes proven (of 40) | refactors flagged (of 19) |
|---|---|---|
| search alone | 5 | 2 |
| search + untrained model | 6 | 3 |
| search + trained model | 6 | 4 |

This is the weak spot. In 23 of the 40 fixes, none of the project's tests reached the changed function, so the search had nothing to start from. Training didn't help here, and the trained model added two false alarms: a NamedTuple that only differs in its repr, and a comparison of an object's internals. Per-case notes are in [`exam/README.md`](exam/README.md).

## The same six projects again, after more work

Those cases were already used up, so this isn't a fresh score. It only shows what changed. Asta can now find tests that reach a function without naming it, and run them under pytest.

| search alone | fixes proven (of 40) | refactors flagged (of 19) |
|---|---|---|
| at the exam | 5 | 2 |
| re-run on 22 December | 9 | 4 |
| the same run, without differences that are only internal | 7 | 3 |

I read the new hits by hand. Two of the four new fixes were real bugs (a Sphinx text wrapper that never stops, and pylint using one process inside a container). The other two only noticed that a private helper was called a different number of times or returned other helper functions. Those no longer count, which gives the last row. That row was worked out from the saved results and not run again.

## Against CodeRabbit

CodeRabbit reviewed 20 of the SymPy bugs and 10 of the refactors.

| | bugs caught (of 20) | refactors flagged (of 10) |
|---|---|---|
| CodeRabbit | 13 | 0 |
| Asta, search alone | 7 | 0 |
| Asta, search + DeepSeek V4.1 Flash | 15 | not measured |

Asta's 15 each come with a script that shows the bug, and hits I doubted by hand are left out. This is not a clean win, though. Asta was improved while looking at these bugs, 20 is a small number, and the first time it ran on them it got 8. With its own 4B model instead of DeepSeek it doesn't beat CodeRabbit. A fair rematch needs bugs neither has seen.
