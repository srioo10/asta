# Asta

**Finds bugs in a code change by running the code before and after it.**

Most review tools read your change and leave comments. Asta runs the old version and the new one on the same inputs. When they disagree, it shows you the script that proves it.

Here's a real bug it found in a change to Python's `packaging`:

```
from packaging.requirements import Requirement
Requirement('pkg === 1.0, != 2.0').specifier

before: SpecifierSet: <SpecifierSet('!=2.0,===1.0')>
now:    InvalidRequirement: Expected comma (within version specifier), semicolon (after version specifier) or end
```

It works on Python, JavaScript, TypeScript, Go, Rust, Java, C, C++, C#, Ruby and PHP. It also times both versions, so it tells you when a change made something slower.

## Try it

You need Linux, Python 3 and `bwrap` (bubblewrap).

```bash
git clone https://github.com/srioo10/asta
cd asta
python3 asta.py path/to/repo                                    # checks your uncommitted work
python3 asta.py path/to/repo --old HEAD~1                       # includes the last commit
python3 asta.py path/to/repo --model agy/gemini-4-hydrogen-high     # adds a model, finds far more
```

Without a model it only works on Python, and nothing leaves your machine. With a hosted model, the changed code and what's around it go to that provider. Everything Asta runs is boxed in, with no network and no way to touch your files.

## How good is it?

I tested it on real bugs from open source Python projects, with the rules fixed before each run:

| Model | Real bugs caught | Harmless changes it called a bug |
|---|---|---|
| Gemini 4 Hydrogen | **56 of 56** | 10 of 40 |
| GPT-6 Luna, much cheaper | 23 of 30 | 7 of 29 |

On 36 of those bugs I also ran CodeRabbit. It found 30, Asta with Gemini found all 36.

The false alarms are its weak spot: about one harmless change in four. Gemini may also have seen some of these projects in training. [All the exams, with every miss](docs/exams.md).

## It learns your project

Every finding has a number, and you can answer it:

```bash
python3 asta.py path/to/repo --meant 3 "empty lists are the caller's job"
python3 asta.py path/to/repo --bug 3
```

It reads your answer the next time something similar comes up. It also keeps the scripts that caught something, and runs them first when that code changes again.

## Limits

- It can only check code it can build and run.
- It can't always tell if you changed something on purpose.
- The finished tests are all on Python. The exam for the other languages is still running.
- A review takes a bit over a minute.

[How it works](docs/how-it-works.md) · [The exams](docs/exams.md) · [Training my own model for it](docs/own-model.md)

[MIT licence](LICENSE)
