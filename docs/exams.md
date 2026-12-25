# The exams

Each exam ran once, on projects Asta had never been run on, with the cases and the pass mark committed first. In short:

| | Reviewer | Bugs caught | Harmless refactors flagged | Passed? |
|---|---|---|---|---|
| second exam | Gemini 4 Hydrogen | 36 of 36 | 3 of 15 | missed on false alarms, by one |
| third exam | Gemini 4 Hydrogen | 20 of 20 | 7 of 25 | missed on false alarms |
| fourth exam | GPT-6 Luna | 23 of 30 | 7 of 29 | missed on both |
| language exam | GPT-6 Luna | 32 of 38 | 6 of 31 | passed on bugs, missed on false alarms |

## The language exam

The first exam outside Python: 38 fixes turned backwards and 31 refactors from 20 projects Asta had never been run on, from CsvHelper and pugixml to jsoup and valibot. The cases and the rules ([`results/lang_rule.md`](../results/lang_rule.md)) were committed first, and it ran once, on Dec 24 and 25, 2026. I read every catch and every flag next to the real commit.

| | bugs caught | refactors wrongly flagged |
|---|---|---|
| C and C++ | 7 of 8 | 2 of 7 |
| C# | 4 of 4 | 1 of 3 |
| Go | 3 of 4 | 1 of 3 |
| Java | 3 of 4 | 0 of 4 |
| JavaScript | 3 of 4 | 0 of 3 |
| PHP | 4 of 4 | 0 of 4 |
| Ruby | 2 of 4 | 0 of 3 |
| Rust | 3 of 3 | 0 of 1 |
| TypeScript | 3 of 3 | 2 of 3 |
| **all** | **32 of 38** | **6 of 31** |

The goal was at least 29 bugs and at most 4 false alarms. It passed on bugs and **missed on false alarms**. 25 of the 32 come with a script that shows the bug, and nothing crashed. With so few cases per language, the rows only show that none of them is broken.

In 4 of the 6 misses Asta had found the exact defect and then talked itself out of it: two went to "hardly anybody would run into it", one to "looks deliberate" and one to "senseless input". 6 refactors ended up in those sections too, so they save false alarms and cost bugs. In the other two it flagged the wrong thing. Once that was only the version number, while the fix was for a pattern that can hang.

Three of the six false alarms are wrong. The other three are true but don't matter much. One of those is still in CLI11 today: an `IsMember` check called on its own accepts an empty string since a cleanup. The command line isn't affected, so I counted it against Asta.

Three catches were close calls. Every answer is in [`results/lang.json`](../results/lang.json), with a note on each of these.

## The fourth exam

30 bugs and 29 refactors from 25 projects Asta had never been run on, from aiohttp and celery to seaborn and wtforms. 24 of the bugs are fixes turned backwards. The other 6 are harder: commits that broke something by accident, played as they happened. The cases, the rules ([`results/exam4_rule.md`](../results/exam4_rule.md)) and the code were committed first, and it ran once. I read every catch and every flag next to the real commit.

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

Every answer is in [`results/exam4.json`](../results/exam4.json), with a note on each flag, each miss and each close call.

## The third exam

20 bug fixes turned backwards and 25 refactors, from 17 projects Asta had never been run on: optuna, narwhals, falcon, cattrs, ipython, tornado, pdfminer.six, typer, kombu, graphql-core, fsspec, twisted, trio, sqlite-utils, tenacity, typeguard and nltk. 28 of the 45 are from the last two months. The cases, the rules ([`results/exam3_rule.md`](../results/exam3_rule.md)) and the code were committed first, and it ran once. I read every catch and every flag next to the real commit.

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

On one twisted refactor the search couldn't start because a package (`h2`) was missing, so only the model reviewed it. Every answer is in [`results/exam3.json`](../results/exam3.json), with a note on each flag. The warning about training data below goes for this exam too.

## The second exam

36 bug fixes turned backwards and 15 refactors from attrs, marshmallow, click, networkx and packaging. The cases and the rules ([`results/exam2_rule.md`](../results/exam2_rule.md)) were committed before any tool saw them, and it was run once. Every "caught" was read next to the real fix, and naming the wrong problem would have counted as a miss.

| | bugs caught (of 36) | with a script that shows it | refactors wrongly flagged (of 15) |
|---|---|---|---|
| Asta, search alone | 8 | 8 | 1 |
| **Asta with Gemini 4 Hydrogen** | **36** | **33** | 3, and it crashed on 1 |
| CodeRabbit (Advanced trial) | 30 | none, it writes comments | 2 |

The goal was at least 90% of the bugs and at most 2 false alarms, so it passed on bugs and missed on false alarms by one. The three: two were public names that a commit removed on purpose, one was a crash with infinite edge weights. The crash on the fourth is fixed since.

Two of the refactors turned out to have real bugs in them. networkx's `k_factor` now crashes on a self-loop, which both tools found. click's `prompt` stopped converting defaults, and click took that back the same day. CodeRabbit found that one. It's the case Asta crashed on, and it finds the bug now that the crash is fixed.

**Read this before trusting 100%.** Gemini may have seen some of these projects during training, fixes included, and so may whatever CodeRabbit runs on. 17 of the 36 are from the last two months, and Asta caught all of those too, but nobody outside Google knows where that model's knowledge ends. It's also 36 bugs in well-tested libraries, each in a change that touches 1 to 6 functions. Every case with both tools' answers is in [`results/exam2.json`](../results/exam2.json).

## The slowdown check

Turned loose on 14 commits that made dask, rich, astroid, pygments and sphinx faster, played backwards, it measured a slowdown of at least 1.5 times in 7. The biggest was in dask,
where building an array write is 353 times slower without the fix (1 ms against 459 ms). Most of the misses are speedups too small to pass 1.5. That was practice. The exam, 32 commits from nine other projects
with its rule in [`results/slow_rule.md`](../results/slow_rule.md), is ready but has no result yet.

## Older results

The results from before the reviewer existed, when a model only wrote extra tests, are in [`results/earlier.md`](../results/earlier.md).
