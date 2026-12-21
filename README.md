# Asta

Asta checks a change to Python code by running it. It copies the code before and after the change, runs both copies on the same inputs, and reports a difference only when it can show one. Each report comes with the input that triggers it and what each version returned or raised.

```
python3 asta.py path/to/repo --old HEAD~1          # check the last commit
python3 asta.py path/to/repo                       # check uncommitted work against HEAD
python3 asta.py path/to/repo --model opencode/deepseek-v4.1-flash-free   # let a model write extra tests when the search finds nothing
```

It needs `bwrap` (bubblewrap), so the code it runs can't touch your files.

## How it finds a difference

1. It runs the project's own tests that reach the changed function, on both copies.
2. It cuts those tests into small pieces and runs the pieces that call the function.
3. It changes the inputs in those pieces and runs them again.
4. If a model is given, the model writes more scripts, and Asta fixes up the imports the model forgot.

A difference only counts if it shows up again in a fresh process with a different hash seed. Some differences are marked minor and don't count as proof: object ids and memory addresses, fingerprints like Dask's token hashes, numpy scalar types, and a timeout when the old code was also slow. A model's script doesn't count if it patches the library, catches exceptions, reads private names, reads type hints or docstrings, or fakes how attributes are found.

## The model

Asta can use any model through opencode or a local llama-server. I also trained one for it: Qwen3-4B-Instruct-2507 with a LoRA adapter (rank 16), in two steps on Kaggle's free T4s.

- Warm-up: supervised training on the model's own scripts that proved planted bugs. There were 672 of them, from 1,231 bugs planted in 9 libraries that aren't used for testing.
- Reinforcement learning: a GRPO-style loop for 59 steps, about 3.2 hours. The reward comes from running each script on both copies. The gain was small: 71% of tries proved the bug over the first 15 steps and 78% over the last 15, on bugs the model could already solve some of the time. It didn't carry over to planted bugs from libraries it hadn't seen (79 of 239 before training, 76 after).

SymPy was never used for training. The adapter isn't published.

## Results

SymPy practice bugs were used while building Asta, so they're burned and only show progress. The exam was run once, at the end, on commits never used before, after the rule for keeping the trained model had been committed (`results/pass_rule.md`).

### Practice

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

### Exam: 60 fresh SymPy fixes, 14 refactors

| | fixes proven (of 60) | refactors flagged (of 14) |
|---|---|---|
| search alone | 29 | 1 |
| untrained model alone | 7 | 0 |
| trained model alone | 10 | 0 |
| search + untrained model | 31 | 1 |
| search + trained model | 32 | 1 |

The flagged refactor (a32c961b, "refactor _pivot") is a real bug. It keeps `@staticmethod` on a method whose new body uses `self`, so SymPy's own test crashes.

### Exam: six projects Asta had never been run on

There were 40 fixes and 19 refactors from sqlalchemy, xarray, sphinx, astroid, pylint and werkzeug.

| | fixes proven (of 40) | refactors flagged (of 19) |
|---|---|---|
| search alone | 5 | 2 |
| search + untrained model | 6 | 3 |
| search + trained model | 6 | 4 |

This is the weak spot. In 23 of the 40 fixes, none of the project's tests reached the changed function, so the search had nothing to start from. Training didn't help here, and the trained model added two false alarms: a NamedTuple that only differs in its repr, and a comparison of an object's internals. Per-case notes are in `results/exam/README.md`.

### The same six projects again, after more work

Those cases were already used up, so this isn't a fresh score. It only shows what changed. Asta can now find tests that reach a function without naming it, and run them under pytest.

| search alone | fixes proven (of 40) | refactors flagged (of 19) |
|---|---|---|
| at the exam | 5 | 2 |
| re-run on 22 December | 9 | 4 |
| the same run, without differences that are only internal | 7 | 3 |

I read the new hits by hand. Two of the four new fixes were real bugs (a Sphinx text wrapper that never stops, and pylint using one process inside a container). The other two only noticed that a private helper was called a different number of times or returned other helper functions. Those no longer count, which gives the last row. That row was worked out from the saved results and not run again.

### Against CodeRabbit

CodeRabbit reviewed 20 of the SymPy bugs and 10 of the refactors.

| | bugs caught (of 20) | refactors flagged (of 10) |
|---|---|---|
| CodeRabbit | 13 | 0 |
| Asta, search alone | 7 | 0 |
| Asta, search + DeepSeek V4.1 Flash | 15 | not measured |

Asta's 15 each come with a script that shows the bug, and hits I doubted by hand are left out. This is not a clean win, though. Asta was improved while looking at these bugs, 20 is a small number, and the first time it ran on them it got 8. With its own 4B model instead of DeepSeek it doesn't beat CodeRabbit. A fair rematch needs bugs neither has seen.

## What's not done

- The next round of training uses real bugs from the history of 24 projects that aren't in any test. The planted ones were one-character changes, and they didn't teach much about real ones.
- Lint is only Ruff's new warnings, and nothing has been trained to make code faster yet.

- DeepSeek isn't in the exam: its free tier was rate-limited for most of the night. GPT-6 Luna was run on what Asta missed, and took it to 40 of 60 on SymPy (37 clearly real) and 13 of 40 on the six projects (11 clearly real). Details in `results/exam/README.md`.
- 55 of 60 was the goal. Asta with its own trained model got 32 of 60 on SymPy and 6 of 40 on the six projects. A much larger hosted model still finds more of what's left.
- Asta only handles Python, and only changes to functions it can import and call.

## Files

- `asta.py` runs both copies, searches, and writes the report. `runner.py` is the process that runs each case.
- `bench.py` builds the SymPy sets from git history. `wild.py` builds the other projects' sets.
- `train.py` covers planted bugs, sampling, scoring, warm-up and RL as Kaggle jobs.
- `versus.py` and `rabbit.py` compare against other reviewers.
- `results/` holds every score file, the keep rule, and the exam.
