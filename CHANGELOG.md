# Changelog

## Unreleased — Focused maintenance

- Fixed: statement-leading nonbreaking spaces, other Unicode whitespace and vertical tabs were stripped before execution, allowing SQL rejected by SQLite to pass rehearsal; preserve them so SQLite reports the failure and the candidate rolls back.
- Added: repeatable `--baseline ID` for `plan` and `run`, with keyword-only `baseline_ids` in the Python API; validate the full manifest, preserve manifest order, reject empty/unknown selections and fingerprint the selected lanes.
- Tests: cover SQLite whitespace fidelity, source preservation and rollback, selection validation, SQL-free plans, stable fingerprints, unchanged default behavior and CLI/report/compare round trips.
- CI: run pinned Ruff and pytest on push and pull requests alongside the existing unittest, reproducible-wheel and installed-entry-point checks; retain the existing platform matrix and action references.
- Docs: refresh English and Chinese usage, add a short Chinese summary to the English README, and document local verification and selected-evidence semantics.

## 0.1.0 — Field-service matrix

First public release. Replays deterministic routes from multiple historical SQLite baselines onto private candidates. The release gate combines named scalar checks with target-schema convergence. Includes explainable failures, JSON comparison and an offline HTML viewer; the bundled illustrative fleet reproduces both a silent data regression and a statement error, followed by successful recovery.

This is an evidence workbench for trusted developers, not a live database copier, production migrator or security sandbox.
