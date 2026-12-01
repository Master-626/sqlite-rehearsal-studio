"""Release contract: use the shipped fixture builder and the real matrix engine."""
import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from sqlite_rehearsal.engine import plan, rehearse


ROOT = Path(__file__).resolve().parents[1]
BUILDER = ROOT / "examples" / "field_service" / "build_demo.py"


def fingerprint(folder):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.iterdir()) if p.is_file()}


class FieldServiceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.demo = Path(temp.name) / "local fixtures"
        self.cmd = [sys.executable, str(BUILDER), "--out", str(self.demo)]
        subprocess.run(self.cmd, check=True, capture_output=True, text=True)
        self.before = fingerprint(self.demo / "baselines")

    def tearDown(self):
        # On both success and failure, include the entire file set: this would
        # detect new journals (not just a changed main DB).
        self.assertEqual(self.before, fingerprint(self.demo / "baselines"))

    def test_manifest_routes_and_recovery(self):
        path = self.demo / "matrix-good.json"
        routes = plan(path)
        self.assertEqual([r["plan"] for r in routes["baselines"]],
                         [["decode-paper-ledger", "labor-register"], ["labor-register"]])
        broken = rehearse(self.demo / "matrix-regression.json")
        self.assertEqual(broken["status"], "failed")
        depot, handset = broken["runs"]
        self.assertEqual(depot["baseline"], "depot-v1")
        self.assertEqual([depot["status"], handset["status"]], ["failed", "passed"])
        self.assertEqual([s["status"] for s in depot["steps"]], ["applied", "applied"])
        self.assertEqual(depot["failure"]["phase"], "assertion")
        self.assertEqual(depot["rollback"], "verified")
        fault = next(a for a in depot["assertions"] if a["id"] == "minutes-match-independent-slips")
        self.assertEqual((fault["expected"], fault["actual"], fault["status"]), (0, 1, "failed"))
        fixed = rehearse(path)
        self.assertEqual(fixed["status"], "passed")
        self.assertEqual(fixed["convergence"]["status"], "match")
        for lane in fixed["runs"]:
            self.assertEqual(len(lane["assertions"]), 4)
            self.assertTrue(all(a["status"] == "passed" for a in lane["assertions"]))
        # Identical final DDL did not protect the old cohort from a data error.
        self.assertEqual(depot["schema_after_sha256"], fixed["runs"][0]["schema_after_sha256"])
        self.assertNotEqual(broken["plan_sha256"], fixed["plan_sha256"])
        self.assertEqual(fixed, rehearse(path))

    def test_split_slip_constraint_points_to_real_statement(self):
        result = rehearse(self.demo / "matrix-constraint.json")
        depot, handset = result["runs"]
        self.assertEqual([depot["status"], handset["status"]], ["failed", "passed"])
        self.assertEqual(depot["rollback"], "verified")
        failure = depot["failure"]
        self.assertEqual((failure["phase"], failure["migration"], failure["statement"]),
                         ("migration", "labor-register", 4))
        self.assertIn("UNIQUE", failure["message"].upper())
        script = (self.demo / "sql" / "02-labor-register-constraint.sql").read_text("utf-8")
        self.assertTrue(script.splitlines()[failure["line"] - 1].startswith("CREATE UNIQUE INDEX "))

    def test_builder_refuses_existing_destination(self):
        retry = subprocess.run(self.cmd, capture_output=True, text=True)
        self.assertEqual(retry.returncode, 2)
        self.assertIn("Could not create demo", retry.stderr)


if __name__ == "__main__":
    unittest.main()
