"""Regression coverage for executing the developer's actual SQL bytes."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from sqlite_rehearsal import engine
from sqlite_rehearsal.protocol import validate_report


class SQLWhitespaceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "client.sqlite"
        self.script = self.root / "upgrade.sql"
        self.manifest = self.root / "matrix.json"
        with closing(sqlite3.connect(self.source)) as db:
            db.executescript("PRAGMA user_version=1; CREATE TABLE task(id INTEGER);"
                             "INSERT INTO task VALUES(1);")
        self.original = self.source.read_bytes()
        self.manifest.write_text(json.dumps({
            "version": 1,
            "name": "SQL fidelity",
            "target": 2,
            "baselines": [{"id": "client", "from": 1, "path": self.source.name}],
            "migrations": [{"id": "upgrade", "from": 1, "to": 2,
                            "path": self.script.name}],
            "assertions": [{"id": "rows", "sql": "SELECT count(*) FROM task", "equals": 2}],
        }), encoding="utf-8")

    def rehearse(self, sql):
        self.script.write_text(sql, encoding="utf-8")
        report = engine.rehearse(self.manifest)
        validate_report(report)
        self.assertEqual(self.source.read_bytes(), self.original)
        return report

    def test_non_sqlite_whitespace_is_not_silently_removed(self):
        # These characters are Python whitespace, but are not SQLite whitespace.
        # Pasting a nonbreaking space into a migration must fail just as it would
        # when the application executes that migration itself.
        for character in ("\u00a0", "\u2003", "\u2028"):
            with self.subTest(character=repr(character)):
                sql = "CREATE TABLE added(value);\n" + character + "INSERT INTO task VALUES(2);"
                with closing(sqlite3.connect(":memory:")) as db:
                    db.execute("CREATE TABLE task(id INTEGER)")
                    with self.assertRaises(sqlite3.Error):
                        db.executescript(sql)
                report = self.rehearse(sql)
                self.assertEqual(report["status"], "failed")
                lane = report["runs"][0]
                self.assertEqual(lane["failure"]["phase"], "migration")
                self.assertEqual(lane["failure"]["statement"], 2)
                self.assertEqual(lane["failure"]["line"], 2)
                self.assertEqual(lane["steps"][0]["statements"], 1)
                self.assertEqual(lane["rollback"], "verified")
                self.assertEqual([item["name"] for item in lane["schema_diff"]["added"]], ["added"])

    def test_leading_vertical_tab_is_not_silently_removed(self):
        sql = "\vINSERT INTO task VALUES(2);"
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE task(id INTEGER)")
            with self.assertRaises(sqlite3.Error):
                db.executescript(sql)
        report = self.rehearse(sql)
        self.assertEqual(report["status"], "failed")
        lane = report["runs"][0]
        self.assertEqual(lane["failure"]["phase"], "migration")
        self.assertEqual(lane["failure"]["statement"], 1)
        self.assertEqual(lane["failure"]["line"], 1)
        self.assertEqual(lane["steps"][0]["statements"], 0)
        self.assertEqual(lane["rollback"], "verified")

    def test_sqlite_whitespace_comments_and_bom_still_replay(self):
        sql = ("\ufeff \t\r\n\f-- header\nCREATE TABLE added(value);"
               "\r\n \t\f/* next */\ufeffINSERT INTO task VALUES(2);\r\n\t\f ")
        report = self.rehearse(sql)
        self.assertEqual(report["status"], "passed", report)
        self.assertEqual(report["runs"][0]["steps"][0]["statements"], 2)

    def test_unicode_whitespace_inside_quoted_identifier_is_preserved(self):
        sql = ('CREATE TABLE "\u00a0record"(value);\n'
               'INSERT INTO "\u00a0record" VALUES(2);\n'
               'INSERT INTO task SELECT value FROM "\u00a0record";')
        report = self.rehearse(sql)
        self.assertEqual(report["status"], "passed", report)
        self.assertEqual(report["runs"][0]["steps"][0]["statements"], 3)
        self.assertEqual(report["runs"][0]["schema_diff"]["added"][0]["name"], "\u00a0record")


if __name__ == "__main__":
    unittest.main()
