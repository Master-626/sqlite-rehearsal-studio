# Data flow and failure boundaries

```text
trusted manifest + local SQL ──► validate graph / fingerprint plan
                                      │
quiescent v1 ─► raw private main+WAL ─► SQLite backup ─► one candidate transaction ─┐
quiescent v2 ─► raw private main+WAL ─► SQLite backup ─► one candidate transaction ─┤
                                                                                 ▼
                            group successful catalog digests ◄── assertions + DDL diff
                                         │
                                         └── evidence JSON ──► standalone HTML / compare
```

### Capture and rollback

1. Paths are relative to a local manifest. The planner disallows parent traversal, URLs, paths outside the manifest root, duplicate IDs and ambiguous version edges. It hashes SQL bytes and finds statement starts with SQLite-aware completion, including trigger bodies. It does not prepare or execute statements.
2. The caller must stop all writers and any process that could checkpoint the WAL, or provide a coherent point-in-time export. A nonempty rollback journal is refused rather than recovered on the source. The engine copies main and (if present) WAL with bounded reads, re-hashes both and checks for drift. SHM is never copied. Matching digests do not prove a live two-file copy was atomic. An omitted WAL cannot always be detected.
3. SQLite first opens the **private** staged pair, rebuilds any required WAL index there, backs up into a second database and normalizes the candidate journal mode. The original paths are only opened for byte reads; ordinary operating-system read metadata such as access time is outside this guarantee.
4. The candidate's actual version must match the lane. The runner owns one transaction for the full route, increments user_version after each edge, and enables foreign keys. Guardrails reject transaction control, attachment, extension loading and unsupported operations. Never rely on them to isolate hostile inputs. This is not a production migration runtime and does not emulate arbitrary app-specific collations, extensions or hooks.
5. Named SELECT assertions run on the candidate. Use an independent source of truth, not just the number of rows in the destination. Errors retain the stage, first failing check or statement/line, and any available candidate-side schema differences. If SQLite already rolled back automatically, the captured catalog may reflect that rollback, not the intermediate schema.
6. On failure the runner attempts rollback and checks the catalog and user_version against the baseline. It does **not** compare every table byte or rehearse a down migration. On success it commits only the disposable candidate. Private files are deleted after each lane (a process crash can leave temporary files; choose a protected temp volume).
7. Group the catalog hashes for passing lanes. The hash includes stored DDL for non-internal tables/indexes/views/triggers. This is intentionally sensitive to textual DDL; different but equivalent definitions may be reported as divergent. It does not prove row equality. One passing lane gives insufficient convergence evidence, not a schema mismatch.

### Cost and trust

Serial lanes bound the number of simultaneous candidates; the per-lane budget checks progress during file copy, backup and VM execution. Disk stalls, rollback, cleanup, some native operations and individual SQL functions are not hard-interrupted. Migrating a large table can require additional journal, temp-sort and index space. Catalogs are kept in memory; routine evidence does not serialize user tables. There is no global CPU, memory or disk quota. Never pass an unreviewed manifest, SQL, database, or output directory supplied by a stranger. Hashes are identifiers, not signatures; restrict access to evidence. See [sample measurements](performance.md).

### Implementation map

- `engine.py`: manifest / route validation, snapshot capture, SQLite authorizers, transaction traces, assertions and convergence.
- `protocol.py`: versioned evidence schema and structural/consistency validation. `comparison.py`: keyed deltas.
- `cli.py`: create-only output, process exit status. `ui.py`: escaped static HTML, no server/JS.
- `examples/field_service`: original synthetic fixture generator, known failure and recovery.
