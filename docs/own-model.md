# Training my own model

I also trained a small model for this: Qwen3-4B-Instruct-2507 with a LoRA adapter, on Kaggle's free T4s. First on 672 of its own scripts that proved planted bugs, then 59 steps of reinforcement learning where the reward was running the script on both versions. It got better at bugs like the ones it trained on (71% to 78%) and not at others (79 of 239 before, 76 after). The planted bugs were one-character changes, and real ones aren't.

The second round learned from real bugs: 566 fixes from 23 projects, played backwards. Every fix came with a test that fails on the bug. Asta cut that test into small scripts, kept the ones that really show the bug, and those were the answers the model learned to write. It only ever saw the change, not the test. [The rule](../results/round2_rule.md) was written first.

On five projects it never learned from, it showed the bug in 24 of 135 fixes, twice as many as before the training (12). That was a pass. Then came the last exam, together with Asta's ordinary search, on 50 other real bugs. The search alone finds 14, with my model it finds 16. I wanted at least five more, so that's a miss, and Asta doesn't use the model. The hosted ones do the reading.

SymPy was never used for training. The adapter isn't published.
