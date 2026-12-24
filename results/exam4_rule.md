# Fourth exam: the rule, written before running it

Written 2026-12-24, before Asta or any model saw one of these changes. The third exam caught all 20 bugs but called 7 of 25 harmless refactors a bug, against a goal of 2. This one checks if that got better on projects nobody has looked at.

**What is tested.** `results/wild_exam4.json`: 30 bugs and 29 harmless refactors from 25 projects that aren't in any earlier exam, practice run or training set. 24 of the bugs are fixes turned backwards, whose own test fails with the bug and passes
without it on this machine. The other 6 are commits that called themselves a refactor or cleanup and broke something that a later commit repaired. `wild.py pick`, `turned` and `guilty` chose them without running Asta.

**What Asta gets.** The same as a user: the change, the project around it, the author's message for real commits (refactors and the 6 that broke something), and the last release. A fix turned backwards has no honest message, so it gets none.
It never gets the title of the fix or its test. 30 seconds of search per function, two reviewers at the same time, up to 3 rounds, and a second look at every claim. The check for slowdowns is off.

**The model** is `opencode/deepseek-v4.1-flash-free`, the one in the README's own example. It's free, and it shares a small hourly limit with the other free models, so the run is spread over many hours. Exam 3 used Gemini, so a different score here comes from the
changes in Asta and from the model together.

**A bug is caught** when Asta says BUG and its script shows the difference the fix is about, or its reason names the same defect. I read every one next to the real fix. "BUG" for another reason is a miss.

**A false alarm** is a harmless refactor where Asta says BUG, unless reading it shows a real break that the project hadn't noticed.

**No verdict** (a crash, or no usable answer) is a miss for a bug and counts against Asta for a refactor.

**Goal:** at least 27 of the 30 bugs, at most 3 false alarms in 29, and no crash.

It runs once. If it stops because the model's quota is gone, it goes on later with the same code, and cases it finished aren't run again. If it misses the goal, the number stands and the README says so.

Possible bias, known up front: the model may have seen these projects in training, fixes included.
