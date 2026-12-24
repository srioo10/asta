# How Asta works

- **Bugs.** A search without any model runs the project's own tests that reach the change, cuts them into small calls and keeps changing the inputs. Meanwhile a model reads the whole change with its callers, twice and independently, says what could go wrong and writes scripts. Asta runs them on both versions, tells the model what really happened, and lets it try again, up to three rounds.
- **A second look.** Every claimed bug goes back to the model with what its script really did. If the change was meant that way, and the model can quote the line that says so, or if only a senseless input shows it, or if the last release already behaved that way, Asta lists it as "behaviour changed, looks deliberate" instead of a bug. It never drops it. The commit message counts as the author's word, so Asta checks what it says against what the script showed.
- **Slowdowns.** It makes the inputs from the tests bigger and times both versions, and the model picks inputs where the difference should be largest. A model's opinion never counts here, only the clock.
- **Speedups** (`--faster`). For a slow function it asks for a faster version, then searches for any input where the two differ. You only see it if there's none and it's measurably quicker.
- **Lint and cleanups.** New Ruff warnings (if Ruff is installed), sorted into likely bug, slow, unused and simpler, plus functions this change made long, deeply nested or a copy of another.

A difference has to show up again in fresh processes with another hash seed. Memory addresses and scripts that patch the library or fake attributes don't count. Rounding, and anything only seen through a private name or a senseless input, is marked minor. A bug the model is sure of but can't show is listed as "likely, not proven".

## Other languages

For Python, a search tries thousands of inputs without any model. For the other ten, the model writes small programs, and Asta builds both versions of the project and runs each program against both. C and C++ run with the address and undefined-behaviour checks on, so a read past the end shows up even when the output looks fine.

It uses the compilers you have, and says so if one is missing. Packages are fetched once, without running their install scripts, and everything after that runs without a network.

## What it learns

- **It keeps its proofs.** When a function changes again, the scripts that caught something there before run first.
- **You can answer it.** Every finding has a number. `--meant 3 "empty lists are the caller's job"` or `--bug 3` tells it what that one was, and it reads your answer the next time something similar comes up.
- **It notices what you take back.** If a difference it showed is undone later, it counts as a real bug, and you don't have to say so.

What it learns can move a finding from "bug" to "looks deliberate", with the script still there. It can't hide one. The file stays on your machine, in `~/.local/share/asta`.

## Files

- `asta.py` runs both copies, searches, and writes the report. `runner.py` is the process that runs each case.
- `langs.py` builds and runs the other languages. `memory.py` is what it learns.
- `bench.py` builds the SymPy sets from git history. `wild.py` builds the other projects' sets, and `abroad.py` the ones in other languages.
- `train.py` trains the small model on planted and real bugs: making the tasks, sampling, scoring, warm-up and RL, as Kaggle jobs.
- `versus.py` and `rabbit.py` compare against other reviewers.
- `results/` holds every score file, the keep rule, and the exam.

The results from before the reviewer existed, when a model only wrote extra tests, are in [`results/earlier.md`](../results/earlier.md).

[MIT licence](../LICENSE).
