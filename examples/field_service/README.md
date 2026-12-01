# Field service · the missing minute

A depot is upgrading a fleet of offline repair terminals. Its old paper ledger
used **−1 for unknown**; a remote inspection could genuinely take **0 recorded
minutes**. Handsets shipped later no longer use the sentinel. Version 3 moves
the per-order duration into a separate labor register and retires the old
column. A second table, `time_slips`, is an independent record: a repair can
have multiple slips, an explicitly recorded zero, or no slips at all.

These are invented assets and transactions, generated locally with no network
access. There are no production files or customer records in the example.
SQLite 3.35+ is required by its `DROP COLUMN` migration.

| Baseline | Route | Distinguishing observation |
| --- | --- | --- |
| `depot-v1` | 1 → 2 → 3 | Order 101 has no time slips; order 102 has one for zero; order 103 has two (35 + 15). |
| `handset-v2` | 2 → 3 | Every order has exactly one slip; an incorrect assumption can pass here. |

### Reproduce from the repository root

Install the project's CLI first. Use a **new directory name** for the builder
and **new file names** for evidence. Each case below uses the *same* baseline files.
With the installed wheel, `sqlite-rehearsal-demo --out demo` is equivalent to
the first command below and does not require a checkout.

```sh
python examples/field_service/build_demo.py --out demo
sqlite-rehearsal-studio plan demo/matrix-regression.json --json demo/plan.json
sqlite-rehearsal-studio run demo/matrix-regression.json --json demo/regression.json --html demo/regression.html
sqlite-rehearsal-studio run demo/matrix-constraint.json --json demo/constraint.json
sqlite-rehearsal-studio run demo/matrix-good.json --json demo/recovered.json --html demo/recovered.html
sqlite-rehearsal-studio run demo/matrix-good.json --json demo/repeated.json
sqlite-rehearsal-studio compare demo/recovered.json demo/repeated.json
```

| Run | Expected exit | What to inspect |
| --- | ---: | --- |
| regression | 1 | Both SQL steps complete on the depot route. The first structural/count check passes. `minutes-match-independent-slips` expects zero mismatches but finds one. |
| constraint | 1 | A proposed unique index aborts the depot route at statement 4 of `labor-register`: order 103 has two valid slips. The handset still passes. |
| good | 0 | Both routes pass all four checks and converge to the same catalog. The failed rehearsal didn't require repairing either source. |
| repeated + compare | 0 | With unchanged fixtures, scripts, runtime, and engine, the second evidence file matches the first. |

Open `demo/regression.html` in your browser. The failing statement is **not** a
syntax error: `COALESCE(labor_minutes, 0)` silently converts the depot's
unknown into a zero. The corrected expression simply copies `labor_minutes`.
The check uses a null-safe per-order comparison against the ledger, so it can
catch errors that a row count or a grand total cannot:

```sql
SELECT count(*) FROM labor_register r
WHERE r.minutes IS NOT (
    SELECT sum(s.minutes) FROM time_slips s WHERE s.order_id = r.order_id
);
```

SQLite's `sum` over no matching slips yields NULL. For order 101 the
regression creates a zero instead; for order 102 both values are genuinely
zero. The `time_slips(order_id)` index supports the correlated lookup. These
are exact domain checks on tiny fixtures, not a generic performance benchmark.

### 中文复现说明

这个虚构的离线维修应用保留两种有不同语义的记录：**未填报工时**和**明确填报 0 分钟**。
旧终端还包含同一工单分两次计时的记录，新终端没有。这些差异决定了两条升级路径会不会暴露回归。
先用上面的命令在新目录生成合成库，再跑故障和修复版本；两个故障用例返回 1 是预期行为。
打开离线 HTML，看旧版本分支实际失败的断言或 SQL 行，以及另一条路径为何仍通过。
修复后的报告应显示两条路径均通过、目标结构一致；重跑并比较应返回 0。整个练习不需要生产数据库。
