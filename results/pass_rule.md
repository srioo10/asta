# When the trained model counts as better

Written down before seeing the trained model's scores (asta-score-1).

Both models are scored by the same code: asta-score-1 for the trained one, asta-score-first rerun for the untrained one.
Each gets 4 tries per task.

The trained model is kept only if, on the real SymPy practice fixes, it shows more real bugs than the untrained model,
counted as commits where at least one of its scripts proves the bug, and it doesn't flag more of the SymPy practice refactors.

The held-out planted bugs from other libraries are reported too, but they don't decide it.
Practice SymPy is never used for training. The final sealed test (fresh SymPy and the six sealed projects) is run once, after this.
