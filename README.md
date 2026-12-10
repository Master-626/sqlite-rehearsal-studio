![SQLite Rehearsal Studio — real cross-version regression matrix](docs/media/cover.png)

# SQLite Rehearsal Studio

[中文说明](README.zh-CN.md) · [Open the broken rehearsal](https://master-626.github.io/sqlite-rehearsal-studio/field-regression.html) · [Watch the walkthrough](https://master-626.github.io/sqlite-rehearsal-studio/#watch) · [Download v0.1.0](https://github.com/Master-626/sqlite-rehearsal-studio/releases/tag/v0.1.0)

**One upgrade, two generations of offline clients, different outcomes.** A depot's old client recorded an unknown labor time as `-1`; a later version used `NULL`. A seemingly harmless `COALESCE(minutes, 0)` invents a zero-minute observation. The new tables and indexes are created successfully. Only one version path fails the data check.

Studio is a release-review tool for desktop and offline-first app maintainers. Give it your **own reviewed SQL**, a set of **quiescent** test databases, and named business assertions. It replays each route on private files and emits a local HTML workbench and a single JSON evidence protocol. It never deploys a migration, opens a service, or connects SQLite to your source database.

## Five-minute rehearsal

Python **3.11+** with SQLite **3.35+** for the bundled example. The wheel and the example generator use only the standard library at runtime. In a virtual environment:

```sh
python -m pip install https://github.com/Master-626/sqlite-rehearsal-studio/releases/download/v0.1.0/sqlite_rehearsal_studio-0.1.0-py3-none-any.whl
sqlite-rehearsal-demo --out fleet
sqlite-rehearsal-studio plan fleet/matrix-regression.json
sqlite-rehearsal-studio run fleet/matrix-regression.json --json failed.json --html failed.html
```

The last command **should exit 1**. Open `failed.html` locally. In the `depot-v1` trace, both migration steps applied; the check `minutes-match-independent-slips` expected **0** inconsistent work orders and found **1**. The newer handset passed. Nothing was written back to either database.

```sh
sqlite-rehearsal-studio run fleet/matrix-good.json --json fixed.json --html fixed.html
sqlite-rehearsal-studio run fleet/matrix-good.json --json repeat.json
sqlite-rehearsal-studio compare fixed.json repeat.json
sqlite-rehearsal-studio compare failed.json fixed.json --json delta.json
```

The fix preserves unknowns rather than turning them into zeros. Both baselines now pass four checks and converge on one catalog fingerprint. The first comparison exits **0** for identical recorded evidence; the second exits **1** and writes a baseline-keyed change ledger. All destinations are **create-only**; use new output names on subsequent runs. Installed from source? `python -m sqlite_rehearsal` is the same CLI.

## What you review

| Question before shipping | Evidence |
| --- | --- |
| Which scripts will an offline v1/v2 client actually traverse? | A SQL-free plan listing per-baseline routes, statement counts and script hashes. |
| Did historical data retain its meaning? | Named scalar checks, expected vs. observed values. Fail fast per baseline, finish the other baselines. |
| Did the routes arrive at the same catalog? | Added, removed and changed DDL; convergence groups among passing baselines. Divergence fails the matrix even if each lane passed individually. |
| Where did the rehearsal fail? | Phase, migration ID, statement ordinal and starting line for SQL errors; named check and values for mismatches. Transaction outcome is separate. |
| Did a repeat exercise different inputs or get a different result? | Database, WAL, normalized snapshot, SQL and plan fingerprints; SQLite version; `compare` aligns baselines and checks by identity. |

[![Actual failed report: version matrix](docs/media/matrix.png)](https://master-626.github.io/sqlite-rehearsal-studio/field-regression.html)

## Bring a project

Start with the generated `fleet/matrix-good.json`. Replace the fixtures with **synthetic, closed** client generations, set their declared `from` versions to their actual `PRAGMA user_version`, and list your migration edges. Each source version has at most one forward edge. Each assertion returns exactly one row and one column, e.g. an independently derived count of unmatched records. Do not derive the expected answer from the transformed column itself.

| Command | Result |
| --- | --- |
| `plan MANIFEST [--baseline ID]... [--json plan.json]` | Validate routes and fingerprint inputs; no SQLite connections or SQL execution. |
| `run MANIFEST --json file.json [--baseline ID]... [--html report.html] [--timeout SECONDS]` | Run the matrix and collect evidence; default cooperative budget: 30 seconds **per baseline**. |
| `report file.json --html report.html` | Re-render saved evidence offline without databases, scripts or a web server. |
| `compare before.json after.json [--json delta.json]` | Compare two v1 evidence packets; this is not a row-by-row database diff. |

**Exit codes:** 0 successful command / passing matrix / identical evidence; 1 completed with failed matrix or changed evidence; 2 invalid input, usage or output error. Nothing from the web is fetched by the runner. Keep app deployment and backups in your existing toolchain.

### Recheck selected client generations

Use a repeatable `--baseline ID` to investigate one client generation or a subset without editing the manifest:

```sh
sqlite-rehearsal-studio plan fleet/matrix-good.json --baseline depot-v1
sqlite-rehearsal-studio run fleet/matrix-good.json --baseline depot-v1 --json depot.json --html depot.html
sqlite-rehearsal-studio run fleet/matrix-good.json --baseline depot-v1 --baseline handset-v2 --json selected.json
```

IDs are exact and case-sensitive. Repeated IDs run once, in manifest order. Unknown IDs are input errors (exit 2). The whole manifest, including excluded paths, migration scripts and routes, is still validated; only selected databases are captured and rehearsed. The plan retains the complete migration inventory, and its fingerprint includes the selected baseline list. Selecting all IDs gives the same plan and evidence as omitting the option.

The verdict and schema convergence cover the selected baselines. A single successful baseline reports `insufficient` convergence because there is no second schema to compare. Omit the selector when reviewing the complete release matrix. Selected evidence uses the existing v1 protocol and works with `report` and `compare`.

The Python API accepts the same selection as a nonempty iterable; `None` keeps the default of all baselines:

```python
from sqlite_rehearsal.engine import plan, rehearse

selected = plan("fleet/matrix-good.json", baseline_ids=["depot-v1"])
evidence = rehearse("fleet/matrix-good.json", baseline_ids=["depot-v1"], timeout_seconds=30)
```

## Boundaries that matter

- **Source:** No SQLite handle ever opens the source or its sidecars. The runner only reads file bytes. Stop all writers first, or use a coherent filesystem snapshot/export. Main + WAL copies from a running app are **not** an atomic snapshot; drift checks cannot make them one.
- **Trust:** Manifests, database files and SQL are trusted developer inputs. Local-path validation and SQLite authorizers are guardrails, **not a sandbox**. Do not download or run third-party SQL through this tool.
- **Rollback:** A failure rolls back the managed candidate transaction when possible. “Verified” refers to transaction state, catalog and version; it is not a full data equivalence test, down migration or production recovery assurance.
- **Cost:** Baselines run sequentially. Staging, candidate, journal and SQL scratch storage consume disk. Assertions can scan or sort arbitrarily large tables. The budget is cooperative, not a RAM/disk quota. [Measured workload and sizing notes](docs/performance.md).
- **Sharing:** Reports contain DDL, object names, check values and fingerprints. They are not anonymized. Only synthetic data is published here.

## Develop and verify

From a source checkout, bootstrap the pinned development tools in a virtual environment:

```sh
python -m pip install setuptools==80.9.0 wheel==0.45.1 ruff==0.14.10 pytest==8.4.2
python -m ruff check .
python -m pytest
```

Pytest resolves the package from `src/`, so these checks work before installing the project. Tests generate synthetic databases in temporary directories and run offline. Runtime dependencies remain limited to the Python standard library.

Also verify the reproducible wheel and its installed entry points:

```sh
python scripts/build_wheel.py --out dist
python -m pip install --force-reinstall --no-index --no-deps --find-links=dist sqlite-rehearsal-studio==0.1.0
python -m unittest discover -s tests -v
python scripts/installed_smoke.py
```

The build script independently builds twice at a fixed timestamp and refuses unequal wheels. Its destination is create-only; use a fresh output directory when repeating the build. [CI](https://github.com/Master-626/sqlite-rehearsal-studio/actions/workflows/verify.yml) runs Ruff, pytest, the original unittest suite, packaging and wheel-only entry points on push and pull requests across Linux, Windows and macOS. [Contributing](CONTRIBUTING.md) · [Architecture & limits](docs/architecture.md) · [Protocol](docs/protocol.md) · [Fixture playbook](examples/field_service/README.md) · [Research & alternatives](docs/research.md).

## 中文摘要

本工具在私有副本上演练多个离线 SQLite 客户端的升级路线，结合业务数据断言与结构收敛检查，输出 JSON 证据和可离线打开的 HTML 报告。新增可重复的 `--baseline ID`，方便只复查指定客户端；完整清单仍会校验，结果与收敛结论仅覆盖所选样本。不指定该参数时保留原有全矩阵行为。使用 `python -m ruff check .` 与 `python -m pytest` 验证源码，运行时无需第三方依赖。完整用法见[中文说明](README.zh-CN.md)。

Original implementation, synthetic examples and captured media. AI-assisted development; no third-party SQL or competitor code included. [MIT](LICENSE).
