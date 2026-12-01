# Why a matrix, not another migrator?

**Decision:** Make the release-review artifact the product. A maintainer brings the exact migration SQL they intend to ship, plus archived, synthetic examples of different installed client versions. The Studio answers which route and business rule changed. It does not own a production version history.

| Evidence reviewed | Implication for this project |
| --- | --- |
| [Android Room migration testing](https://developer.android.com/training/data-storage/room/migrating-db-versions#test) distinguishes structural validation from data verification and recommends testing the full migration history. | Reproduce the same business invariant on two incoming routes; include data that a fresh install cannot reveal. No Android runtime required. |
| [dbmate](https://github.com/amacneil/dbmate) applies versioned migrations and maintains a history. | Use your existing deployment engine. No history table, discovery, generation or deploy command here. |
| [SQLite Rehearsal](https://github.com/KanadeK/sqlite-rehearsal) runs up/check/down against a database copy. [SQLite Contract Rehearsal](https://github.com/KanadeK/sqlite-contract-rehearsal) exercises old SQL client probes. | Snapshot replay and invariants alone would duplicate existing tools. Our unit of review is a **fleet**: deterministic routes, schema convergence groups, a keyed evidence delta, and a shareable offline viewer. Not a down-script verifier or an old-reader/writer emulator. |
| [SQLite WAL documentation](https://www.sqlite.org/wal.html#read_only_databases) explains that read-only connections may still require shared-memory state and that the WAL is part of the database state. [Backup API](https://www.sqlite.org/backup.html) supplies a SQLite-aware snapshot operation. | Never connect SQLite to the input. Require a quiescent export; stage the WAL and main file privately, let SQLite rebuild its own index, and back up only from that private location. |

This is a documentation and product-overlap review, not an interview study or evidence of demand volume. All fixtures, implementation, diagrams and recorded workflows in this repository were created for this project. No competitor source or external SQL was imported.
