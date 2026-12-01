# Time and storage on large baselines

An indexed assertion does not make the entire rehearsal sublinear. To avoid SQLite
touching the source or its WAL shared-memory index, each lane makes a private
physical copy, checks for input drift, runs SQLite backup on the staged copy and
fingerprints the normalized candidate. This work is proportional to the input size.
The source must already be quiescent. A hash check is not a substitute for an atomic
filesystem snapshot of a live database and its WAL.

## Try three workloads

From a source checkout, with a local temporary directory on a volume with free space:

```sh
python scripts/benchmark.py --rows 200000 --payload-bytes 256 --mode all
```

The script builds one disposable, synthetic SQLite file. It reuses its **contents**,
not a previous rehearsal: each workload starts a new lane, makes its own copies and
checks the result. No connection to a real application database is accepted.
Use `--mode indexed`, `--mode scan`, or `--mode rewrite` to isolate a workload.
A nonzero exit means that a check failed or the input digest changed.

| Workload | Developer SQL checked by the rehearsal | Sample wall time |
| --- | --- | ---: |
| indexed | Add a constant-default column, look up the final row by integer primary key | 0.6727 s |
| scan | Add the same column, sum `length(payload)` across all rows | 0.8277 s |
| rewrite | Add the column, update it on every row, sum the stored values | 1.6818 s |

**Sampling conditions:** one run of the command above on Windows/AMD64, Python
3.12.10, SQLite 3.49.1. The source contained 200,000 rows with one 256-byte
`zeroblob` per row; 54,759,424 bytes on disk. Both sums returned 51,200,000.
Source SHA-256 before and after all three workloads:
`26e645e4a3a2b16d65d995897e52bf3f48e69ea2569f5f39ba70d5d9c3340f3b`.
Times include planning, capture, migration, assertion, evidence collection and
temporary-directory cleanup, but not fixture creation or the benchmark's separate
before/after digest check. Filesystem cache was not flushed between workloads.
These are single observations, not a throughput guarantee or a cold-disk comparison.

## Budget for your case

- Lanes run sequentially. Budget disk for the *largest* lane's staged database and
  WAL, normalized candidate, rollback journal, any transient sort/index files, and
  growth caused by your SQL. A table rebuild can temporarily require much more than
  twice the input size. No fixed disk multiplier is safe.
- Input bytes are streamed in 1 MiB chunks. The catalog diff reads application
  object definitions, not table contents. Named assertions should start with indexed
  probes and aggregate deliberately. SQL or schema text can still consume substantial
  memory; this process has no sandbox or enforced RSS/disk quota.
- New constraint violations are checked with SQLite foreign keys enabled. To audit
  **existing** orphans, opt into a possibly expensive named scalar assertion:
  `SELECT count(*) FROM pragma_foreign_key_check`, expected `0`. A matching schema
  fingerprint does not imply data equivalence.
- The default per-lane budget is 30 seconds (60 for this benchmark). File hashing,
  backup and SQLite VM operations cooperatively check the deadline; individual OS
  calls, rollback and cleanup are not hard-deadline limited. Increase the budget
  only after checking disk space and understanding the query workload.
- For larger datasets, repeat on representative storage and distributions. This
  sample is not representative of fragmented field databases, encrypted databases,
  application-defined functions, busy WAL writers, or a production upgrade SLA.
