# Third exam: the rule, written before running it

Written 2026-12-22, before Asta or any model saw one of these changes. The second exam caught every bug but raised 3 false alarms and crashed once in
15 refactors, so this one has more refactors than bugs.

**What is tested.** `results/wild_exam3.json`: 20 real bugs (a fix turned backwards) and 25 refactors from 17 projects that aren't in any earlier exam,
practice run or training set: optuna, narwhals, falcon, cattrs, ipython, tornado, pdfminer.six, typer, kombu, graphql-core, fsspec, twisted, trio,
sqlite-utils, tenacity, typeguard and nltk. `wild.py pick` chose them without running Asta: the newest commits first, at most 2 bugs and 3 refactors per
project, and the first of every project before the second of any. A bug is in only if the fix's own test failed before the fix and passed after it on this
machine. For a refactor, the nearest tests had to pass on both sides. zarr, streamlink, urllib3 and filelock were tried too and had nothing that fit.
Whoever tuned Asta saw the titles go by while picking and nothing else.

**Asta** is what `asta.py --model agy/gemini-4-hydrogen-high` does, without the check for slowdowns: 30 seconds of search per function, two reviewers at the
same time, up to 3 rounds, and a second look at every bug they claim. It gets the change to the code and the project around it. It never gets the commit
title, the fix or its tests. Tests, docs and changelogs are the same on both sides of every case, because a fix played backwards would otherwise show a
test being taken away. That costs Asta evidence on the refactors. Answers where Gemini used a tool are thrown away.

**A bug is caught** when Asta says BUG and either its script shows the difference the fix is about, or its reason names the same defect. I read every one
next to the real fix. "BUG" with a wrong reason is a miss. So is a bug that only shows up in the lower tier, "looks deliberate".

**A false alarm** is a refactor where Asta says BUG, unless reading it shows a real break that the project hadn't noticed. What lands in the lower tier isn't
a false alarm, and is counted separately.

**No verdict** (a crash, or no usable answer from the model) is a miss for a bug and counts against Asta for a refactor.

**Goal:** at least 90% of the bugs caught (18 of 20), at most 2 false alarms in 25, and no crash.

It runs once, 2 cases at a time, in the order of the file. All 45 don't fit in what's left of Gemini's five-hour quota, so the first 20 run now and the
other 25 after it resets at 23:19, with the same code. If it fails, the number stands. If the quota still ends early, it stops there and the README says how
many cases ran.

Possible bias, known up front: Gemini may have seen these projects in training, fixes included. 28 of the 45 changes are from the last two months.

The version tested is the commit that adds this file. It was tuned on the second exam's cases, which are spent, and on rich, dask and pygments.
`wild.py review` runs it.
