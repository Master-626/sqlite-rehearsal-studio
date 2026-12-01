"""Build a self-contained synthetic field-service matrix. Only creates new files."""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path


BASE_SCHEMA = """
CREATE TABLE work_orders (
    id INTEGER PRIMARY KEY,
    asset TEXT NOT NULL,
    labor_minutes INTEGER
);
CREATE TABLE time_slips (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES work_orders(id),
    minutes INTEGER NOT NULL CHECK (minutes >= 0)
);
"""

# Each slip is an independently entered observation, not derived from the
# work order's roll-up. The independent ledger is the oracle for the fixture.
PAPER_ORDERS = [(101, "Booster pump", -1), (102, "Gate relay", 0),
                (103, "Cooling fan", 50), (104, "Drain trap", 12)]
PAPER_SLIPS = [(301, 102, 0), (302, 103, 35), (303, 103, 15), (304, 104, 12)]
APP_ORDERS = [(205, "Intake valve", 18, "handset"), (206, "Beacon", 0, "handset"),
              (207, "Panel latch", 42, "handset")]
APP_SLIPS = [(401, 205, 18), (402, 206, 0), (403, 207, 42)]

ASSERTIONS = [
    {
        "id": "every-order-has-a-register",
        "sql": ("SELECT count(*) FROM work_orders w LEFT JOIN labor_register r "
                "ON r.order_id = w.id WHERE r.order_id IS NULL"),
        "equals": 0,
    }, {
        "id": "minutes-match-independent-slips",
        "sql": ("SELECT count(*) FROM labor_register r WHERE r.minutes IS NOT "
                "(SELECT sum(s.minutes) FROM time_slips s WHERE s.order_id = r.order_id)"),
        "equals": 0,
    }, {
        "id": "zero-minute-visits-survive",
        "sql": ("SELECT count(*) FROM (SELECT order_id FROM time_slips GROUP BY order_id "
                "HAVING sum(minutes) = 0) z LEFT JOIN labor_register r "
                "ON r.order_id = z.order_id WHERE r.minutes IS NOT 0"),
        "equals": 0,
    }, {
        "id": "slips-still-link-to-orders",
        "sql": ("SELECT count(*) FROM time_slips s LEFT JOIN work_orders w "
                "ON w.id = s.order_id WHERE w.id IS NULL"),
        "equals": 0,
    }
]


def make_baseline(path: Path, version: int, upgrade: str) -> None:
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(BASE_SCHEMA)
        if version == 1:
            db.executemany("INSERT INTO work_orders VALUES (?, ?, ?)", PAPER_ORDERS)
            slips = PAPER_SLIPS
        else:
            db.executescript(upgrade)
            db.executemany("INSERT INTO work_orders VALUES (?, ?, ?, ?)", APP_ORDERS)
            slips = APP_SLIPS
        db.executemany("INSERT INTO time_slips VALUES (?, ?, ?)", slips)
        db.execute(f"PRAGMA user_version={version:d}")
        db.commit()


def build(out: Path) -> None:
    if sqlite3.sqlite_version_info < (3, 35, 0):
        raise ValueError("This example uses ALTER TABLE DROP COLUMN (SQLite 3.35+).")
    # Do not reuse an existing directory, even if empty. This also prevents
    # SQLite from opening a pre-existing file or following a stale symlink.
    out.mkdir(parents=True, exist_ok=False)
    src = Path(__file__).resolve().parent / "sql"
    sql_dir = out / "sql"
    sql_dir.mkdir()
    for name in ["01-decode-paper-ledger.sql", "02-labor-register.sql",
                 "02-labor-register-regression.sql", "02-labor-register-constraint.sql"]:
        shutil.copyfile(src / name, sql_dir / name)
    baseline_dir = out / "baselines"
    baseline_dir.mkdir()
    upgrade = (sql_dir / "01-decode-paper-ledger.sql").read_text(encoding="utf-8")
    make_baseline(baseline_dir / "depot-v1.db", 1, upgrade)
    make_baseline(baseline_dir / "handset-v2.db", 2, upgrade)

    for case, suffix in [("good", ""), ("regression", "-regression"), ("constraint", "-constraint")]:
        manifest = {
            "version": 1,
            "name": "Field service / Labor register",
            "target": 3,
            "baselines": [
                {"id": "depot-v1", "from": 1, "path": "baselines/depot-v1.db"},
                {"id": "handset-v2", "from": 2, "path": "baselines/handset-v2.db"},
            ],
            "migrations": [
                {"id": "decode-paper-ledger", "from": 1, "to": 2,
                 "path": "sql/01-decode-paper-ledger.sql"},
                {"id": "labor-register", "from": 2, "to": 3,
                 "path": f"sql/02-labor-register{suffix}.sql"},
            ],
            "assertions": ASSERTIONS,
        }
        (out / f"matrix-{case}.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="a directory that does not yet exist")
    args = parser.parse_args()
    try:
        build(args.out)
    except (FileExistsError, ValueError) as exc:
        parser.exit(2, f"Could not create demo: {exc}\n")
    print("Created two synthetic baselines and matrix-{good,regression,constraint}.json")


if __name__ == "__main__":
    main()
