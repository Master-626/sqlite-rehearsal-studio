"""End-to-end entry point and offline report reader contract tests."""

from contextlib import closing
import json
import os
from html.parser import HTMLParser
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from sqlite_rehearsal.ui import render_report


class Markup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []
        self.links = []
        self.ids = set()

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.add(attrs["id"])
        if tag == "a":
            self.links.append(attrs.get("href"))


class InterfaceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.db = self.root / "depot.db"
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript("CREATE TABLE tickets(id INTEGER); INSERT INTO tickets VALUES(1); PRAGMA user_version=1;")
        (self.root / "upgrade.sql").write_text("CREATE INDEX ticket_ids ON tickets(id);", encoding="utf-8")
        self.manifest = {
            "version": 1, "name": 'Dispatch <next> & "north"', "target": 2,
            "baselines": [{"id": "depot", "from": 1, "path": self.db.name}],
            "migrations": [{"id": "build-index", "from": 1, "to": 2, "path": "upgrade.sql"}],
            "assertions": [{"id": "ticket-count", "sql": "SELECT count(*) FROM tickets", "equals": 1}],
        }
        self.save()

    def save(self):
        (self.root / "matrix.json").write_text(json.dumps(self.manifest), encoding="utf-8")

    def cli(self, *args, code=0):
        env = os.environ.copy()
        # A source checkout and an installed wheel must both work from an unrelated cwd.
        src = Path(__file__).resolve().parents[1] / "src"
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(src), env.get("PYTHONPATH")]))
        env["PYTHONUTF8"] = "1"
        result = subprocess.run(
            [sys.executable, "-m", "sqlite_rehearsal", *args],
            cwd=self.root, env=env, capture_output=True, text=True, encoding="utf-8", timeout=20,
        )
        self.assertEqual(result.returncode, code, msg=result.stdout + result.stderr)
        self.assertNotIn("Traceback (most recent call last)", result.stderr)
        return result

    def test_plan_rehearse_render_compare(self):
        before = self.db.read_bytes()
        self.assertEqual(json.loads(self.cli("plan", "matrix.json").stdout)["baselines"][0]["plan"], ["build-index"])
        self.cli("plan", "matrix.json", "--json", "plan.json")
        self.cli("run", "matrix.json", "--json", "run.json", "--html", "run.html")
        self.cli("report", "run.json", "--html", "read.html")
        report = (self.root / "run.html").read_text(encoding="utf-8")
        self.assertEqual(report, (self.root / "read.html").read_text(encoding="utf-8"))
        for snippet in ("Dispatch &lt;next&gt; &amp; &quot;north&quot;", "ticket-count", "ticket_ids", "Snapshot identity", "not-needed"):
            self.assertIn(snippet, report)
        self.assertEqual(json.loads(self.cli("compare", "run.json", "run.json").stdout)["status"], "identical")
        self.manifest["assertions"][0]["equals"] = 3
        self.save()
        failure = self.cli("run", "matrix.json", "--json", "failed.json", "--html", "failed.html", code=1)
        self.assertIn("depot: assertion", failure.stdout)
        self.assertIn("Failure at assertion", (self.root / "failed.html").read_text(encoding="utf-8"))
        self.cli("compare", "run.json", "failed.json", "--json", "changes.json", code=1)
        changes = json.loads((self.root / "changes.json").read_text(encoding="utf-8"))
        self.assertIn("assertions[ticket-count].expected", {d["field"] for d in changes["changes"]})
        self.assertEqual(before, self.db.read_bytes())

    def test_reject_unsupported_evidence_and_nonfinite_budget(self):
        result = self.cli("report", "matrix.json", "--html", "no.html", code=2)
        self.assertIn("report", result.stderr)
        for payload in ('{"protocol":"a","protocol":"b"}', '{"x":NaN}', '[1,2]'):
            (self.root / "bad.json").write_text(payload, encoding="utf-8")
            self.cli("report", "bad.json", "--html", "no.html", code=2)
        self.cli("run", "matrix.json", "--timeout", "inf", "--json", "no.json", code=2)
        self.assertFalse((self.root / "no.json").exists())
        self.assertFalse((self.root / "no.html").exists())

    def test_output_collisions_never_replace_files(self):
        manifest = (self.root / "matrix.json").read_bytes()
        self.cli("plan", "matrix.json", "--json", "matrix.json", code=2)
        self.assertEqual((self.root / "matrix.json").read_bytes(), manifest)
        (self.root / "old.html").write_bytes(b"keep")
        self.cli("run", "matrix.json", "--json", "new.json", "--html", "old.html", code=2)
        self.assertEqual((self.root / "old.html").read_bytes(), b"keep")
        self.assertFalse((self.root / "new.json").exists())
        self.cli("run", "matrix.json", "--json", "depot.db-wal", code=2)
        self.assertFalse((self.root / "depot.db-wal").exists())

    def test_hardlink_alias_refused(self):
        alias = self.root / "alias.json"
        try:
            os.link(self.db, alias)
        except OSError:
            self.skipTest("hard links unavailable on this filesystem")
        before = self.db.read_bytes()
        self.cli("run", "matrix.json", "--json", alias.name, code=2)
        self.assertEqual(self.db.read_bytes(), before)

    def test_report_content_cannot_introduce_active_markup(self):
        self.cli("run", "matrix.json", "--json", "run.json")
        data = json.loads((self.root / "run.json").read_text(encoding="utf-8"))
        text = "游标 </style><script>document.write(1)</script>"
        data["name"] = text
        data["runs"][0]["schema_diff"]["added"][0]["sql"] = text
        report = render_report(data)
        self.assertIn("游标 &lt;/style&gt;&lt;script&gt;", report)
        parsed = Markup()
        parsed.feed(report)
        for tag in ("script", "form", "img", "iframe", "object", "link"):
            self.assertNotIn(tag, parsed.tags)
        self.assertIn("default-src 'none'", report)
        self.assertTrue(parsed.links)
        self.assertTrue(all(link.startswith("#") and link[1:] in parsed.ids for link in parsed.links))


if __name__ == "__main__":
    unittest.main()
