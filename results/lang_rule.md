# The language exam: the rule, written before running it

Written 2026-12-24, before Asta or any model saw one of these changes.

**What is tested.** `results/lang_exam.json`: 38 bugs and 31 harmless refactors from 20 popular projects that weren't used in practice, in Java, C and C++, C#, Go, Rust, JavaScript, TypeScript, Ruby and PHP. `abroad.py dig` took the newest commits that fit, by the
same rules for every project: up to 3 changed source files, up to 150 changed lines, and for a fix a test that came with it. Every case builds on this machine, on both sides.

**What Asta gets.** A bug is a real fix played backwards. It comes without its title and its test, because both would give it away. A refactor is played as it happened, with its message and the project's last release.

**A bug is caught** when Asta says BUG and its script shows the difference the fix is about, or its reason names the same defect. I read every one next to the real fix. "BUG" for another reason is a miss.

**A false alarm** is a harmless refactor where Asta says BUG, unless reading it shows a real break that the project hadn't noticed.

**No verdict** (a crash, or no usable answer) is a miss for a bug and counts against Asta for a refactor.

**The model** is `opencode/deepseek-v4.1-flash-free`, same as in exam 4.

**Goal:** at least 29 of the 38 bugs and at most 4 false alarms in 31. Each language's own numbers are published too, but with 4 to 15 cases each they only show if something is broken.

It runs once, and stops and goes on with the quota like exam 4. If it misses the goal, the number stands and the README says so.

Possible bias, known up front: the model may have seen these projects in training, fixes included.

## Changed before the run, 2026-12-24

Nobody and no model has seen Asta's answer to any case here yet. Two things are different from the text above, the goal isn't.

- **The model is GPT-6 Luna,** through a private Kaggle benchmark task. The free opencode models answer about once a day by now, so the run would have taken weeks. Kaggle sometimes sends back empty text when it limits the rate. An empty answer is asked again and never
  counted as Asta's.
- **Asta has a new kind of answer: "behaviour changed, but hardly anybody would run into it".** For a claim that would be called a bug, the model says five times how likely the project's maintainers are to fix it. If the average is under 40 of 100, it moves to that section of the report.
  **Only the BUG list counts here,** for bugs and for false alarms, so a real bug that lands in that section is a miss. How many bugs and refactors landed there is published next to the score.

What practice with this model and this code says to expect, on 28 changes from other projects in ten languages: 13 of 19 bugs caught, with 3 more in the new section, and 0 of 9 refactors called a bug. That is a little under the goal of 29 in 38.

## The result, 2026-12-25

32 of 38 bugs, 6 false alarms in 31 refactors, no crash. **It passes on bugs and misses on false alarms.** 4 of the 6 missed bugs and 6 refactors landed in the softer sections. Three catches and two false alarms were close calls. With all three catches taken away it would be 29, still enough. With both false alarms excused it would be 4, which would pass, but the Python exam counted the same kind of thing as a false alarm, so this one does too. The answers with a note on each are in `lang.json`.
