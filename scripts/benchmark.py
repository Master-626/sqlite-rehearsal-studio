"""Benchmark three *synthetic* offline rehearsal workloads. No production input option."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

# Source checkout only; never search for a project relative to the invoking directory.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from sqlite_rehearsal.engine import rehearse  # noqa: E402


def file_hash(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=100_000)
    parser.add_argument("--payload-bytes", type=int, default=256)
    parser.add_argument("--timeout", type=float, default=60, help="cooperative seconds per rehearsal")
    parser.add_argument("--mode", choices=("indexed", "scan", "rewrite", "all"), default="all")
    args = parser.parse_args(argv)
    if not (1 <= args.rows <= 2_000_000 and 1 <= args.payload_bytes <= 65536 and
            args.rows * args.payload_bytes <= 512 * 1024**2):
        parser.error("use 1–2,000,000 rows, 1–65,536 bytes/row, and at most 512 MiB of payload")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("timeout must be a positive finite number")

    with tempfile.TemporaryDirectory(prefix="studio-benchmark-") as tmp:
        root = Path(tmp)
        db = root / "device.sqlite"
        with closing(sqlite3.connect(db)) as connection:
            connection.execute("PRAGMA page_size=4096")
            connection.execute("CREATE TABLE packet(id INTEGER PRIMARY KEY, payload BLOB NOT NULL)")
            connection.executemany("INSERT INTO packet VALUES(?, zeroblob(?))",
                                   ((i, args.payload_bytes) for i in range(1, args.rows + 1)))
            connection.execute("PRAGMA user_version=1")
            connection.commit()

        original = file_hash(db)
        modes = ("indexed", "scan", "rewrite") if args.mode == "all" else (args.mode,)
        results = []
        for name in modes:
            migration = "ALTER TABLE packet ADD COLUMN octets INTEGER NOT NULL DEFAULT 0;"
            if name == "indexed":
                query = f"SELECT octets FROM packet WHERE id={args.rows}"
                expected = 0
            elif name == "scan":
                query = "SELECT sum(length(payload)) FROM packet"
                expected = args.rows * args.payload_bytes
            else:
                migration += "\nUPDATE packet SET octets=length(payload);"
                query = "SELECT sum(octets) FROM packet"
                expected = args.rows * args.payload_bytes
            (root / "advance.sql").write_text(migration, encoding="utf-8")
            manifest = {"name": "Synthetic scale run", "version": 1, "target": 2,
                        "baselines": [{"id": "device", "from": 1, "path": db.name}],
                        "migrations": [{"id": name, "from": 1, "to": 2, "path": "advance.sql"}],
                        "assertions": [{"id": "workload-check", "sql": query, "equals": expected}]}
            path = root / "matrix.json"
            path.write_text(json.dumps(manifest), encoding="utf-8")
            start = time.perf_counter()
            report = rehearse(path, timeout_seconds=args.timeout)
            elapsed = time.perf_counter() - start
            lane = report["runs"][0]
            results.append({"mode": name, "status": lane["status"], "seconds": round(elapsed, 4),
                            "failure": lane["failure"], "plan_sha256": report["plan_sha256"],
                            "actual": lane["assertions"][0]["actual"] if lane["assertions"] else None})
        unchanged = file_hash(db) == original
        print(json.dumps({"sample": "sequential wall time, one observation per workload",
                          "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
                          "os": platform.system(), "architecture": platform.machine(),
                          "rows": args.rows, "payload_bytes_per_row": args.payload_bytes,
                          "database_bytes": db.stat().st_size, "source_sha256": original,
                          "source_unchanged": unchanged, "runs": results}, indent=2))
        return int(not unchanged or any(r["status"] != "passed" for r in results))


if __name__ == "__main__":
    raise SystemExit(main())
