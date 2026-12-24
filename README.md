# Asta

Asta reviews a code change by running it. It keeps a copy of the project from before the change, runs both versions on the same inputs, and shows you the script where they part ways.

It works on Python, JavaScript, TypeScript, Go, Rust, Java, C, C++, C#, Ruby and PHP.

With Gemini 4 Hydrogen it found **all 56 of 56** real bugs in two exams on open source Python projects, and backed 49 of them with a script. CodeRabbit took the first of the two and found 30 of 36. With the much cheaper GPT-6 Luna it found 23 of 30 in the newest one. It also cries wolf: about one harmless refactor in four gets called a bug. ([The exams](#the-newest-exam))

```
python3 asta.py path/to/repo --model agy/gemini-4-hydrogen-high                 # check uncommitted work against HEAD
python3 asta.py path/to/repo --old HEAD~1 --model opencode/deepseek-v4.1-flash-free
python3 asta.py path/to/repo                                                    # no model, nothing leaves the machine
```

A finding looks like this. It's a real one, from a change in `packaging`:

```
from packaging.requirements import Requirement
Requirement('pkg === 1.0, != 2.0').specifier

before: SpecifierSet: <SpecifierSet('!=2.0,===1.0')>
now:    InvalidRequirement: Expected comma (within version specifier), semicolon (after version specifier) or end
```

And this is what it says about a slowdown. The change replaced `list(dict.fromkeys(items))` with a loop:

```
shop/cart.py  unique takes 61 times longer (1 ms before, 81 ms now) for unique(list(range(6000)))
```

It needs `bwrap` (bubblewrap): everything it runs is boxed in with no network and no way to touch your files. With a hosted model, the changed code and what's around it are sent to that provider.

## Other languages

For Python, a search tries thousands of inputs without any model. For the other ten, the model writes small programs, and Asta builds both versions of the project and runs each program against both. C and C++ run with the address and undefined-behaviour checks on, so a read past the end shows up even when the output looks fine.

It uses the compilers you have, and says so if one is missing. Packages are fetched once, without running their install scripts, and everything after that runs without a network.

## It learns your project

- **It keeps its proofs.** When a function changes again, the scripts that caught something there before run first.
- **You can answer it.** Every finding has a number. `--meant 3 "empty lists are the caller's job"` or `--bug 3` tells it what that one was, and it reads your answer the next time something similar comes up.
- **It notices what you take back.** If a difference it showed is undone later, it counts as a real bug, and you don't have to say so.

What it learns can move a finding from "bug" to "looks deliberate", with the script still there. It can't hide one. The file stays on your machine, in `~/.local/share/asta`.

## What it checks

- **Bugs.** A search without any model runs the project's own tests that reach the change, cuts them into small calls and keeps changing the inputs. Meanwhile a model reads the whole change with its callers, twice and independently, says what could go wrong and writes scripts. Asta runs them on both versions, tells the model what really happened, and lets it try again, up to three rounds.
- **A second look.** Every claimed bug goes back to the model with what its script really did. If the change was meant that way, and the model can quote the line that says so, or if only a senseless input shows it, or if the last release already behaved that way, Asta lists it as "behaviour changed, looks deliberate" instead of a bug. It never drops it. The commit message counts as the author's word, so Asta checks what it says against what the script showed.
- **Slowdowns.** It makes the inputs from the tests bigger and times both versions, and the model picks inputs where the difference should be largest. A model's opinion never counts here, only the clock.
- **Speedups** (`--faster`). For a slow function it asks for a faster version, then searches for any input where the two differ. You only see it if there's none and it's measurably quicker.
- **Lint and cleanups.** New Ruff warnings (if Ruff is installed), sorted into likely bug, slow, unused and simpler, plus functions this change made long, deeply nested or a copy of another.

A difference has to show up again in fresh processes with another hash seed. Memory addresses and scripts that patch the library or fake attributes don't count. Rounding, and anything only seen through a private name or a senseless input, is marked minor. A bug the model is sure of but can't show is listed as "likely, not proven".

## The newest exam

30 bugs and 29 refactors from 25 projects Asta had never been run on, from aiohttp and celery to seaborn and wtforms. 24 of the bugs are fixes turned backwards. The other 6 are harder: commits that broke something by accident, played as they happened. The cases, the rules ([`results/exam4_rule.md`](results/exam4_rule.md)) and the code were committed first, and it ran once. I read every catch and every flag next to the real commit.

| Asta with GPT-6 Luna | |
|---|---|
| bugs caught | **23 of 30** |
| fixes turned backwards | 21 of 24 |
| commits that broke something by accident | 2 of 6 |
| caught with a script that shows it | 15 |
| refactors wrongly flagged | 7 of 29 |
| crashes | 0 |

The goal was at least 27 bugs and at most 3 false alarms, so it **missed both**. The model is a smaller one than in the exam below, and Asta changed in between, so the two scores can't be compared directly.

One refactor it flagged was a real bug. aiohttp had rewritten how it puts websocket messages together, and masked messages that arrived in pieces came out empty. That was released in 3.11.17 and fixed the next day.

Asta now asks how likely the maintainers are to fix what it found, and moves the unlikely ones out of the bug list into a section of their own. That kept 5 more refactors from being called a bug. It also cost 2 real bugs, in botocore and apispec: Asta had found them and put them in that section. They count as missed.

Every answer is in [`results/exam4.json`](results/exam4.json), with a note on each flag, each miss and each close call.

## The third exam

20 bug fixes turned backwards and 25 refactors, from 17 projects Asta had never been run on: optuna, narwhals, falcon, cattrs, ipython, tornado, pdfminer.six, typer, kombu, graphql-core, fsspec, twisted, trio, sqlite-utils, tenacity, typeguard and nltk. 28 of the 45 are from the last two months. The cases, the rules ([`results/exam3_rule.md`](results/exam3_rule.md)) and the code were committed first, and it ran once. I read every catch and every flag next to the real commit.

| Asta with Gemini 4 Hydrogen | |
|---|---|
| bugs caught | **20 of 20** |
| with a script that shows a difference | 16 |
| refactors wrongly flagged | 7 of 25 |
| crashes | 0 |
| time per review | 77 seconds (median) |

The goal was at least 18 bugs, at most 2 false alarms and no crash. It passed on bugs and crashes and **missed on false alarms**.

It flagged an eighth refactor, and that one was a real bug. tenacity had dropped a check that was "always true", so `Retrying(wait=None)` crashed on the first retry. No test noticed. tenacity fixed it the next day.

Five of the seven false alarms are true differences that the author wanted: a renamed setting, a method with a new argument, a new error, guards taken out, plainer rounding. One needs a kind of template the class never supported, and one failed before the change too. The second look was built to stop these. It worked on the cases I tuned it on and stopped none here. Where the reason was written down, it was mostly in the commit message, which Asta didn't read then. It does now.

On one twisted refactor the search couldn't start because a package (`h2`) was missing, so only the model reviewed it. Every answer is in [`results/exam3.json`](results/exam3.json), with a note on each flag. The warning about training data below goes for this exam too.

## The second exam

36 bug fixes turned backwards and 15 refactors from attrs, marshmallow, click, networkx and packaging. The cases and the rules ([`results/exam2_rule.md`](results/exam2_rule.md)) were committed before any tool saw them, and it was run once. Every "caught" was read next to the real fix, and naming the wrong problem would have counted as a miss.

| | bugs caught (of 36) | with a script that shows it | refactors wrongly flagged (of 15) |
|---|---|---|---|
| Asta, search alone | 8 | 8 | 1 |
| **Asta with Gemini 4 Hydrogen** | **36** | **33** | 3, and it crashed on 1 |
| CodeRabbit (Advanced trial) | 30 | none, it writes comments | 2 |

The goal was at least 90% of the bugs and at most 2 false alarms, so it passed on bugs and missed on false alarms by one. The three: two were public names that a commit removed on purpose, one was a crash with infinite edge weights. The crash on the fourth is fixed since.

Two of the refactors turned out to have real bugs in them. networkx's `k_factor` now crashes on a self-loop, which both tools found. click's `prompt` stopped converting defaults, and click took that back the same day. CodeRabbit found that one. It's the case Asta crashed on, and it finds the bug now that the crash is fixed.

**Read this before trusting 100%.** Gemini may have seen some of these projects during training, fixes included, and so may whatever CodeRabbit runs on. 17 of the 36 are from the last two months, and Asta caught all of those too, but nobody outside Google knows where that model's knowledge ends. It's also 36 bugs in well-tested libraries, each in a change that touches 1 to 6 functions. Every case with both tools' answers is in [`results/exam2.json`](results/exam2.json).

## The slowdown check

Turned loose on 14 commits that made dask, rich, astroid, pygments and sphinx faster, played backwards, it measured a slowdown of at least 1.5 times in 7. The biggest was in dask,
where building an array write is 353 times slower without the fix (1 ms against 459 ms). Most of the misses are speedups too small to pass 1.5. That was practice. The exam, 32 commits from nine other projects
with its rule in [`results/slow_rule.md`](results/slow_rule.md), is ready but has no result yet.

## My own model

I also trained a small model for this: Qwen3-4B-Instruct-2507 with a LoRA adapter, on Kaggle's free T4s. First on 672 of its own scripts that proved planted bugs, then 59 steps of reinforcement learning where the reward was running the script on both versions. It got better at bugs like the ones it trained on (71% to 78%) and not at others (79 of 239 before, 76 after). The planted bugs were one-character changes, and real ones aren't.

The second round has started, and it learns from real bugs: 566 fixes from 23 projects, played backwards. Every fix came with a test that fails on the bug. Asta cuts that test into small scripts, keeps the ones that really show the bug, and those are the answers the model learns to write. It only ever sees the change, not the test. Five of the projects are held out to judge it, and [the rule](results/round2_rule.md) was written first. Until it wins, the hosted models do the reading.

SymPy was never used for training. The adapter isn't published.

## Limits

- It can only judge code it can build and call. The search without a model is Python only.
- The finished exams are all Python. In the other languages it caught 13 of 19 bugs in practice and flagged none of 9 refactors, but I picked those by hand and worked on it with them. Their exam, 69 real commits, is under way.
- It needs a before and an after. It reviews changes, it doesn't audit a codebase from scratch.
- Without a model it only finds what the project's tests come near.
- It can't tell well whether a change in behaviour was meant. Expect about one false alarm in four refactors.
- A review takes a bit over a minute per change and about 3 model calls, plus the check for slowdowns.
- If the model is missing, out of quota or talks nonsense, you still get what the search found, and the report says what wasn't reviewed.

## Files

- `asta.py` runs both copies, searches, and writes the report. `runner.py` is the process that runs each case.
- `langs.py` builds and runs the other languages. `memory.py` is what it learns.
- `bench.py` builds the SymPy sets from git history. `wild.py` builds the other projects' sets, and `abroad.py` the ones in other languages.
- `train.py` trains the small model on planted and real bugs: making the tasks, sampling, scoring, warm-up and RL, as Kaggle jobs.
- `versus.py` and `rabbit.py` compare against other reviewers.
- `results/` holds every score file, the keep rule, and the exam.

The results from before the reviewer existed, when a model only wrote extra tests, are in [`results/earlier.md`](results/earlier.md).

[MIT licence](LICENSE).
