# Evidence v1

[JSON Schema](evidence.schema.json) · [Actual failing evidence](field-regression.json) · [Recovered evidence](field-recovered.json) · [Their change ledger](field-delta.json).

The engine emits UTF-8 JSON with protocol `sqlite-rehearsal/v1`. `run`, `report` and `compare` use the same contract. The JSON Schema describes field types. The Python reader also verifies that results agree with the listed successful schema groups. Neither authenticates origin.

| Scope | Key | What it identifies |
| --- | --- | --- |
| Matrix | `plan_sha256` | Named plan incl. routes, paths, SQL identities and assertion expectations; not the bytes of the baseline DBs. |
| Matrix | `sqlite_version` | SQLite used for replay; different engines can produce different results. |
| Lane | `snapshot.database_sha256`, `wal_sha256` | Bytes read from the quiescent input pair; absent WAL is null. |
| Lane | `snapshot.snapshot_sha256` | Normalized private SQLite backup before replay, not a final/data-equivalence digest. |
| Lane | `steps`, `assertions`, `failure` | Only what was reached. Statement number and start line are one-based, not character offsets. Steps marked applied in a failed lane may subsequently be rolled back. |
| Lane | `schema_before_sha256`, `schema_after_sha256`, `schema_diff` | Canonical catalog rows before, candidate/observed after, and changes to stored definitions. Unavailable hashes are null. |
| Lane | `rollback` | not-started, not-needed, verified (transaction/catalog/version), or unverified. |
| Matrix | `convergence` | Groups successful lanes by final catalog. match / diverged / insufficient; a divergent result rejects the matrix. |

**Interpretation.** No timestamps, durations, absolute temp paths or random run IDs enter the report. Exact repeatability assumes the same DB/WAL bytes, manifest, script bytes (including line endings), SQLite build and deterministic SQL. SQLite functions such as random() or wall clock time invalidate that assumption. A passing report means the recorded assertions passed; unasserted data can differ.

**Selected baselines.** `plan` and `run` accept repeatable `--baseline ID` selectors (Python: `baseline_ids`). The complete manifest is validated, then only the selected lanes appear in the plan and evidence. `plan_sha256` includes that selected list while retaining the complete migration inventory and assertion identities. Selection order and duplicate selectors do not change the fingerprint; manifest order remains authoritative. Matrix status and convergence cover only these lanes. Selecting all baselines produces the same evidence as the default, without changing the v1 schema.

**Comparison.** The `sqlite-rehearsal/compare-v1` ledger includes operation (add/remove/replace), field, before/after and the stable baseline ID, or null for matrix-level changes. It aligns assertions by ID; script order remains meaningful. A change in SQL bytes, even a comment, can change plan identity without changing business outcomes. Equal evidence for two failed runs is still a failed rehearsal, not approval to ship. Use the `run` exit code as the release gate.

**Consumer compatibility.** Reject unknown protocol majors; tolerate additional v1 fields. Validate before rendering, escape report content, and cap untrusted input at the application boundary. This protocol is for local developer evidence; DDL, failed values and object names may be sensitive.
