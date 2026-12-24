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

## Changed before the run, 2026-12-24

Nobody and no model has seen Asta's answer to any case here yet. Two things are different from the text above, the goal isn't.

- **The model is GPT-6 Luna,** through a private Kaggle benchmark task. The free opencode models answer about once a day by now, so the run would have taken weeks. Kaggle sometimes sends back empty text when it limits the rate. An empty answer is asked again and never
  counted as Asta's.
- **Asta has a new kind of answer: "behaviour changed, but hardly anybody would run into it".** For a claim that would be called a bug, the model says five times how likely the project's maintainers are to fix it. If the average is under 40 of 100, it moves to that section of the report.
  **Only the BUG list counts here,** for bugs and for false alarms, so a real bug that lands in that section is a miss. How many bugs and refactors landed there is published next to the score.

What practice with this model and this code says to expect, on 52 Python changes from other projects: 9 of 45 harmless changes called a bug, one of them a real regression, and 3 of 7 breaking ones caught, with 2 more in the new section. That is worse than the goal. The goal stays where it was.

## The result, 2026-12-24

23 of 30 bugs, 7 false alarms in 29 refactors, no crash. **It misses the goal on both.** 2 of the 7 missed bugs and 5 refactors landed in the new section. An eighth flagged refactor (aiohttp 1d00bd2c) had a real bug that the project fixed the next day, so it isn't a false alarm. One close call, pre-commit 30566198, is counted as a miss. The answers with a note on each are in `exam4.json`.
