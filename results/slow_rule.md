# Slowdown exam: the rule, written before running it

Written 2026-12-22, before Asta or any model saw one of these changes.

**What is tested.** `results/slow_exam.json`: 32 commits from networkx, sympy, packaging, more-itertools, markdown-it-py, jsonschema,
werkzeug, boltons and attrs whose title says they made something faster. They're turned backwards, so each one makes the code slower.
They were picked by title and size only (1 to 3 files, 1 to 6 functions, the newest 4 per project since 2023). Nobody checked how much faster they really were,
so some may be too small to measure. Those stay in and count as missed.

**Asta** first grows the inputs from the project's own tests (`slows`), then lets DeepSeek V4.1 Flash (free, through opencode) write inputs, up to 3 rounds (`slower`). It never sees the title.

**A slowdown is caught** when a script gives the same answer on both versions and takes at least 1.5 times as long on the slower one, best of five runs each, and at least 20 ms.
A model's opinion never counts, only the clock.

**A false alarm** is one of the 15 refactors from `results/wild_exam2_here.json` reported as slower, unless a second timing run by hand shows the same slowdown.

**Goal:** at least 70% caught, no false alarms.

It runs once. The 14 commits in `results/slow_practice.json` (dask, rich, sphinx, astroid, pygments) are for fixing what breaks before that.

Changed before the run: the model was going to be Gemini, but its quota ran out. Practice with DeepSeek ended at 7 of 14. The misses were speedups under 1.5 times, one that
only exists on Windows, and nothing was tuned on them.
