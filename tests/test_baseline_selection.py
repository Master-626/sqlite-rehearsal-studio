"""Selected rehearsals preserve the full-manifest and evidence contracts."""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from sqlite_rehearsal import engine
from sqlite_rehearsal.comparison import compare
from sqlite_rehearsal.protocol import validate_report
from sqlite_rehearsal.ui import render_report


class BaselineSelectionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / "matrix.json"
        self.alpha = self.root / "alpha.sqlite"
        self.beta = self.root / "beta.sqlite"
        with closing(sqlite3.connect(self.alpha)) as db:
            db.executescript("CREATE TABLE task(id INTEGER); INSERT INTO task VALUES(1);"
                             "PRAGMA user_version=1;")
        self.beta.write_bytes(self.alpha.read_bytes())
        (self.root / "upgrade.sql").write_text("CREATE INDEX task_ids ON task(id);", encoding="utf-8")
        self.manifest = {
            "version": 1, "name": "Selected clients", "target": 2,
            "baselines": [{"id": name, "from": 1, "path": f"{name}.sqlite"}
                          for name in ("alpha", "beta")],
            "migrations": [{"id": "index", "from": 1, "to": 2, "path": "upgrade.sql"}],
            "assertions": [{"id": "row-count", "sql": "SELECT count(*) FROM task", "equals": 1}],
        }
        self.save()

    def save(self):
        self.path.write_text(json.dumps(self.manifest), encoding="utf-8")

    def cli(self, *args, code=0):
        env = os.environ.copy()
        src = Path(__file__).resolve().parents[1] / "src"
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(src), env.get("PYTHONPATH")]))
        env["PYTHONUTF8"] = "1"
        result = subprocess.run(
            [sys.executable, "-m", "sqlite_rehearsal", *args], cwd=self.root, env=env,
            capture_output=True, text=True, encoding="utf-8", timeout=20,
        )
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result

    def test_selecting_all_preserves_default_plan_and_evidence(self):
        ids = ["beta", "alpha", "beta"]
        self.assertEqual(engine.plan(self.path), engine.plan(self.path, baseline_ids=ids))
        self.assertEqual(engine.rehearse(self.path), engine.rehearse(self.path, baseline_ids=ids))

    def test_subset_plan_is_sql_free_and_has_a_stable_distinct_fingerprint(self):
        with patch.object(sqlite3, "connect", side_effect=AssertionError("plan must not open SQLite")):
            full = engine.plan(self.path)
            selected = engine.plan(self.path, baseline_ids=["beta"])
            repeated = engine.plan(self.path, baseline_ids=iter(["beta", "beta"]))
        self.assertEqual(selected, repeated)
        self.assertEqual([lane["id"] for lane in selected["baselines"]], ["beta"])
        self.assertEqual(selected["migrations"], full["migrations"])
        self.assertNotEqual(selected["plan_sha256"], full["plan_sha256"])

    def test_only_selected_sources_are_captured_and_evidence_remains_usable(self):
        self.beta.write_bytes(b"not a database" * 20)
        before = {p.name: p.read_bytes() for p in self.root.iterdir()}
        with patch.object(engine, "_capture", wraps=engine._capture) as capture:
            report = engine.rehearse(self.path, baseline_ids=["alpha", "alpha"])
        self.assertEqual(capture.call_count, 1)
        self.assertTrue(capture.call_args.args[0].samefile(self.alpha))
        self.assertEqual(report["status"], "passed")
        self.assertEqual([lane["baseline"] for lane in report["runs"]], ["alpha"])
        self.assertEqual(report["convergence"]["status"], "insufficient")
        self.assertEqual(report["plan_sha256"], engine.plan(self.path, baseline_ids=["alpha"])["plan_sha256"])
        validate_report(report)
        self.assertIn("row-count", render_report(report))
        self.assertEqual(compare(report, engine.rehearse(self.path, baseline_ids=["alpha"]))["status"], "identical")
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.root.iterdir()})
        self.assertEqual(engine.rehearse(self.path)["status"], "failed")

    def test_selected_failure_still_fails_the_matrix(self):
        with closing(sqlite3.connect(self.beta)) as db:
            db.execute("INSERT INTO task VALUES(2)")
            db.commit()
        report = engine.rehearse(self.path, baseline_ids=["beta"])
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["runs"][0]["failure"]["assertion"], "row-count")
        self.assertEqual(report["convergence"], {"status": "insufficient", "groups": []})
        validate_report(report)

    def test_invalid_selections_fail_before_opening_sqlite(self):
        for selected in ([], ["missing"], ["alpha", "missing"], "alpha", b"alpha", 7, [1], [""]):
            for operation in (engine.plan, engine.rehearse):
                with self.subTest(selected=selected, operation=operation.__name__), (
                    patch.object(sqlite3, "connect", side_effect=AssertionError("invalid selection ran SQL"))
                ), self.assertRaises(engine.ConfigError):
                    operation(self.path, baseline_ids=selected)

    def test_selection_still_validates_excluded_paths_and_routes(self):
        self.beta.unlink()
        for operation in (engine.plan, engine.rehearse):
            with self.subTest(operation=operation.__name__), self.assertRaisesRegex(engine.ConfigError, "missing"):
                operation(self.path, baseline_ids=["alpha"])
        self.beta.write_bytes(self.alpha.read_bytes())
        self.manifest["baselines"][1]["from"] = 0
        self.save()
        with self.assertRaisesRegex(engine.ConfigError, "no route"):
            engine.plan(self.path, baseline_ids=["alpha"])

    def test_cli_repeated_selection_and_filtered_run_report(self):
        plan = json.loads(self.cli("plan", "matrix.json", "--baseline", "beta", "--baseline", "alpha",
                                   "--baseline", "beta").stdout)
        self.assertEqual(plan, engine.plan(self.path))
        self.beta.write_bytes(b"not a database" * 20)
        result = self.cli("run", "matrix.json", "--baseline", "alpha", "--json", "selected.json",
                          "--html", "selected.html")
        self.assertIn("1/1 baselines passed", result.stdout)
        report = json.loads((self.root / "selected.json").read_text(encoding="utf-8"))
        self.assertEqual([lane["baseline"] for lane in report["runs"]], ["alpha"])
        self.cli("report", "selected.json", "--html", "rendered.html")
        self.assertEqual((self.root / "selected.html").read_bytes(), (self.root / "rendered.html").read_bytes())
        self.cli("run", "matrix.json", "--baseline", "beta", "--json", "failed.json", code=1)
        self.cli("compare", "selected.json", "failed.json", code=1)

    def test_cli_unknown_selection_creates_no_outputs(self):
        for command in ("plan", "run"):
            with self.subTest(command=command):
                args = [command, "matrix.json", "--baseline", "missing", "--json", "absent.json"]
                if command == "run":
                    args.extend(["--html", "absent.html"])
                result = self.cli(*args, code=2)
                self.assertIn("unknown baseline id(s): missing", result.stderr)
                self.assertFalse((self.root / "absent.json").exists())
                self.assertFalse((self.root / "absent.html").exists())


if __name__ == "__main__":
    unittest.main()
