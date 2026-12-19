"""AUra's evaluation framework.

A versioned dataset, a runner that drives the real stack, and a report that
keeps provenances apart. Entry point: `python scripts/evaluate.py`.

The one rule this package exists to enforce: **a synthetic benchmark can show
that the evaluation code works; it cannot show that AUra answers AU Bank
questions correctly.** Results are reported per provenance and are never
merged into a single headline score. See `docs/evaluation.md`.
"""
