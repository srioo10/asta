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
