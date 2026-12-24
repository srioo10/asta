# Training my own model

I also trained a small model for this: Qwen3-4B-Instruct-2507 with a LoRA adapter, on Kaggle's free T4s. First on 672 of its own scripts that proved planted bugs, then 59 steps of reinforcement learning where the reward was running the script on both versions. It got better at bugs like the ones it trained on (71% to 78%) and not at others (79 of 239 before, 76 after). The planted bugs were one-character changes, and real ones aren't.

The second round has started, and it learns from real bugs: 566 fixes from 23 projects, played backwards. Every fix came with a test that fails on the bug. Asta cuts that test into small scripts, keeps the ones that really show the bug, and those are the answers the model learns to write. It only ever sees the change, not the test. Five of the projects are held out to judge it, and [the rule](../results/round2_rule.md) was written first. Until it wins, the hosted models do the reading.

SymPy was never used for training. The adapter isn't published.
