"""Engine integration tests. Every database, including WAL inputs, is synthetic."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from sqlite_rehearsal import engine


class Project(unittest.TestCase):
    def setUp(self):
        self.private = tempfile.TemporaryDirectory()
        self.addCleanup(self.private.cleanup)
        self.root = Path(self.private.name)
        self.path = self.root / "matrix.json"
        self.db = self.root / "old.sqlite"
        self.sql = self.root / "advance.sql"
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript("PRAGMA user_version=1; CREATE TABLE task(id INTEGER PRIMARY KEY);"
                               "INSERT INTO task VALUES(1);")
        self.sql.write_text("ALTER TABLE task ADD COLUMN done INTEGER DEFAULT 0;\n"
                            "CREATE INDEX by_done ON task(done);", encoding="utf-8")
        self.m = {"name": "Field Devices", "version": 1, "target": 2,
                  "baselines": [{"id": "old", "path": self.db.name, "from": 1}],
                  "migrations": [{"id": "advance", "path": self.sql.name, "from": 1, "to": 2}],
                  "assertions": [{"id": "work-intact", "sql": "SELECT sum(done=0) FROM task",
                                  "equals": 1}]}
        self.save()

    def save(self):
        self.path.write_text(json.dumps(self.m), encoding="utf-8")

    def lane(self):
        self.save()
        return engine.rehearse(self.path)["runs"][0]

    def test_success_is_reproducible_with_schema_evidence(self):
        before = self.db.read_bytes()
        report = engine.rehearse(self.path)
        self.assertEqual(report, engine.rehearse(self.path))
        self.assertEqual(report["status"], "passed")
        lane = report["runs"][0]
        self.assertEqual(lane["rollback"], "not-needed")
        self.assertEqual(lane["plan"], ["advance"])
        self.assertEqual(lane["steps"][0]["statements"], 2)
        self.assertEqual(lane["steps"][0]["sha256"], hashlib.sha256(self.sql.read_bytes()).hexdigest())
        self.assertEqual(lane["snapshot"]["database_sha256"], hashlib.sha256(before).hexdigest())
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual([x["name"] for x in lane["schema_diff"]["changed"]], ["task"])
        self.assertEqual([x["name"] for x in lane["schema_diff"]["added"]], ["by_done"])
        self.assertNotEqual(lane["schema_before_sha256"], lane["schema_after_sha256"])
        self.assertEqual(lane["assertions"][0]["actual"], 1)
        self.assertEqual(report["convergence"]["status"], "insufficient")
        self.assertNotIn(str(self.root), json.dumps(report))

    def test_plan_is_not_execution_and_hash_commits_inputs(self):
        with patch.object(sqlite3, "connect", side_effect=AssertionError("no SQLite for plan")):
            one = engine.plan(self.path)
            self.assertEqual(one["migrations"][0]["statements"], 2)
            self.assertEqual(one["baselines"][0]["plan"], ["advance"])
            self.m["assertions"][0]["equals"] = 2
            self.save()
            two = engine.plan(self.path)
            self.assertNotEqual(one["plan_sha256"], two["plan_sha256"])
            self.sql.write_text("-- design note\n" + self.sql.read_text(), encoding="utf-8")
            self.assertNotEqual(two["plan_sha256"], engine.plan(self.path)["plan_sha256"])

    def test_wal_bytes_replayed_and_source_sidecars_untouched(self):
        # Fixture writer is idle throughout capture; committed frames are not checkpointed.
        with closing(sqlite3.connect(self.db)) as writer:
            self.assertEqual(writer.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
            writer.execute("PRAGMA wal_autocheckpoint=0")
            writer.execute("INSERT INTO task VALUES(2)")
            writer.commit()
            files = [self.db, Path(str(self.db) + "-wal"), Path(str(self.db) + "-shm")]
            before = [f.read_bytes() for f in files]
            self.m["assertions"][0]["equals"] = 2
            lane = self.lane()
            self.assertEqual(lane["status"], "passed", lane["failure"])
            self.assertEqual(lane["snapshot"]["wal_sha256"], hashlib.sha256(before[1]).hexdigest())
            self.assertEqual([f.read_bytes() for f in files], before)

    def test_nonempty_rollback_journal_fails_closed(self):
        j = Path(str(self.db) + "-journal")
        j.write_bytes(b"not empty")
        lane = self.lane()
        self.assertEqual(lane["failure"]["phase"], "snapshot")
        self.assertIn("rollback journal", lane["failure"]["message"])
        self.assertEqual(j.read_bytes(), b"not empty")

    def test_source_drift_stops_replay(self):
        original = engine._stream
        injected = []
        def change_main(path, deadline, copy=None):
            result = original(path, deadline, copy)
            # Runner temp paths may have a short-name or symlink alias on
            # Windows/macOS. Compare the actual file, not path spelling.
            if copy is not None and path.samefile(self.db):
                with self.db.open("ab") as handle:
                    handle.write(b"concurrent-change")
                injected.append(True)
            return result
        with patch.object(engine, "_stream", side_effect=change_main):
            lane = self.lane()
        self.assertEqual(injected, [True])
        self.assertEqual(lane["status"], "failed")
        self.assertIn("source drift", lane["failure"]["message"])
        self.assertEqual(lane["steps"], [])

    def test_wrong_user_version_cannot_apply(self):
        self.m["baselines"][0]["from"] = 2
        lane = self.lane()
        self.assertEqual(lane["failure"]["phase"], "baseline")
        self.assertEqual(lane["steps"], [])

    def test_sql_failure_pinpoints_line_and_rolls_back_candidate(self):
        self.sql.write_text("-- first\nCREATE TABLE transient(x);\n\n"
                            "/* next; */ -- note\n  INSERT INTO missing VALUES(1);",
                            encoding="utf-8")
        lane = self.lane()
        self.assertEqual(lane["failure"]["statement"], 2)
        self.assertEqual(lane["failure"]["line"], 5)
        self.assertEqual(lane["failure"]["migration"], "advance")
        self.assertEqual(lane["rollback"], "verified")
        self.assertEqual(lane["steps"][0]["status"], "failed")
        self.assertEqual(lane["steps"][0]["statements"], 1)
        self.assertEqual(lane["schema_diff"]["added"][0]["name"], "transient")

    def test_multistep_failure_rolls_back_prior_steps(self):
        self.m["target"] = 3
        later = self.root / "later.sql"
        later.write_text("bad syntax;", encoding="utf-8")
        self.m["migrations"].append({"id": "later", "path": later.name, "from": 2, "to": 3})
        lane = self.lane()
        self.assertEqual([s["status"] for s in lane["steps"]], ["applied", "failed"])
        self.assertEqual(lane["rollback"], "verified")
        self.assertEqual(lane["failure"]["migration"], "later")

    def test_trigger_body_and_quoted_semicolons_are_one_statement(self):
        self.sql.write_text("""-- semicolon ; in a comment
            CREATE TABLE actions(msg);
            CREATE TRIGGER log_task AFTER INSERT ON task BEGIN
              INSERT INTO actions VALUES('one;two');
              INSERT INTO actions VALUES('it''s;done');
            END;
            INSERT INTO task VALUES(2); -- trail
            /* nothing; */""", encoding="utf-8")
        self.m["assertions"][0].update(sql="SELECT count(*) FROM actions", equals=2)
        lane = self.lane()
        self.assertEqual(lane["steps"][0]["statements"], 3)
        self.assertEqual(lane["status"], "passed", lane["failure"])

    def test_assertion_failure_keeps_candidate_diff(self):
        self.m["assertions"][0]["equals"] = 12
        lane = self.lane()
        self.assertEqual(lane["failure"]["assertion"], "work-intact")
        self.assertEqual(lane["assertions"][0]["actual"], 1)
        self.assertEqual(lane["assertions"][0]["expected"], 12)
        self.assertEqual(lane["assertions"][0]["status"], "failed")
        self.assertEqual(lane["rollback"], "verified")
        self.assertEqual(lane["schema_diff"]["added"][0]["name"], "by_done")

    def test_read_only_scalar_contract(self):
        for query in ["DELETE FROM task RETURNING id", "SELECT 1 UNION ALL SELECT 2",
                      "SELECT 1,2", "SELECT 1 WHERE 0", "SELECT x'00'", "SELECT 1e999",
                      "SELECT printf('%05000d', 1)", "PRAGMA user_version=9"]:
            with self.subTest(query=query):
                self.m["assertions"][0]["sql"] = query
                lane = self.lane()
                self.assertEqual(lane["failure"]["phase"], "assertion")
                self.assertEqual(lane["rollback"], "verified")

    def test_alter_table_drop_column_uses_sqlite_temp_catalog_internally(self):
        self.sql.write_text("ALTER TABLE task ADD COLUMN obsolete; ALTER TABLE task DROP COLUMN obsolete;",
                            encoding="utf-8")
        self.m["assertions"][0].update(sql="SELECT count(*) FROM task", equals=1)
        lane = self.lane()
        self.assertEqual(lane["status"], "passed", lane["failure"])

    def test_null_is_not_empty_result(self):
        self.m["assertions"][0].update(sql="SELECT NULL", equals=None)
        self.assertEqual(self.lane()["status"], "passed")

    def test_deny_unmanaged_or_external_operations(self):
        outside = self.root / "unauthorized.db"
        escaped = str(outside).replace("'", "''")
        for sql in ["BEGIN;", "COMMIT;", "SAVEPOINT mine;", "PRAGMA user_version=9;",
                    "PRAGMA writable_schema=ON;", f"ATTACH '{escaped}' AS other;",
                    f"VACUUM INTO '{escaped}';", "SELECT load_extension('nope');",
                    "CREATE TEMP TABLE ephemeral(x);", "SELECT 1;"]:
            with self.subTest(sql=sql):
                self.sql.write_text(sql, encoding="utf-8")
                lane = self.lane()
                self.assertEqual(lane["failure"]["phase"], "migration", lane)
                self.assertEqual(lane["rollback"], "verified")
                self.assertFalse(outside.exists())

    def test_atomic_rollback_after_deferred_fk_violation(self):
        self.sql.write_text("""CREATE TABLE child(job INTEGER REFERENCES task(id)
                                DEFERRABLE INITIALLY DEFERRED);
                             INSERT INTO child VALUES(99);""", encoding="utf-8")
        self.m["assertions"][0].update(sql="SELECT 1", equals=1)
        lane = self.lane()
        self.assertEqual(lane["failure"]["phase"], "commit")
        self.assertEqual(lane["rollback"], "verified")

    def test_existing_foreign_key_orphans_can_be_checked_explicitly(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("PRAGMA foreign_keys=OFF; CREATE TABLE child(job REFERENCES task(id));"
                             "INSERT INTO child VALUES(99);")
        self.m["assertions"][0].update(sql="SELECT count(*) FROM pragma_foreign_key_check", equals=0)
        lane = self.lane()
        self.assertEqual(lane["failure"]["phase"], "assertion")
        self.assertEqual(lane["assertions"][0]["actual"], 1, lane)
        self.assertEqual(lane["rollback"], "verified")

    def test_multiple_lanes_run_after_failure(self):
        other = self.root / "old2.sqlite"
        other.write_bytes(self.db.read_bytes())
        self.m["baselines"].insert(0, {"id": "wrong", "path": other.name, "from": 2})
        self.save()
        report = engine.rehearse(self.path)
        self.assertEqual(report["status"], "failed")
        self.assertEqual([r["status"] for r in report["runs"]], ["failed", "passed"])

    def test_convergence_compares_stored_schema_not_data(self):
        other = self.root / "old2.sqlite"
        other.write_bytes(self.db.read_bytes())
        self.m["baselines"].append({"id": "fleet", "path": other.name, "from": 1})
        self.save()
        self.assertEqual(engine.rehearse(self.path)["convergence"]["status"], "match")
        with closing(sqlite3.connect(other)) as db:
            db.execute("CREATE TABLE legacy(id)")
        report = engine.rehearse(self.path)
        self.assertEqual(report["status"], "failed")
        self.assertEqual([r["status"] for r in report["runs"]], ["passed", "passed"])
        self.assertEqual(report["convergence"]["status"], "diverged")

    def test_explicit_timeout_and_invalid_timeout(self):
        report = engine.rehearse(self.path, timeout_seconds=1e-12)
        self.assertEqual(report["runs"][0]["failure"]["phase"], "snapshot")
        for invalid in (0, -1, True, float("nan"), float("inf")):
            with self.subTest(invalid=invalid), self.assertRaises(engine.ConfigError):
                engine.rehearse(self.path, timeout_seconds=invalid)

    def test_long_running_query_observes_sqlite_vm_deadline(self):
        clock = [10.0]
        self.m["assertions"][0].update(sql="""WITH RECURSIVE n(x) AS
            (VALUES(0) UNION ALL SELECT x+1 FROM n WHERE x<100000)
            SELECT max(x) FROM n""", equals=100000)
        original = engine._guard
        def timed_guard(readonly):
            inner = original(readonly)
            def authorize(action, *args):
                if readonly and action == sqlite3.SQLITE_RECURSIVE:
                    clock[0] = 100.0
                return inner(action, *args)
            return authorize
        with patch.object(engine.time, "monotonic", side_effect=lambda: clock[0]), (
                patch.object(engine, "_guard", side_effect=timed_guard)):
            lane = self.lane()
        self.assertEqual(lane["failure"]["phase"], "assertion")
        self.assertIn("time budget", lane["failure"]["message"])
        self.assertEqual(lane["rollback"], "verified")

    def test_reject_paths_outside_project_and_remote_urls(self):
        for bad in ["../unexpected.sql", "https://example.invalid/script.sql", "file:unsafe.sql",
                    str(self.sql.resolve())]:
            with self.subTest(path=bad), self.assertRaises(engine.ConfigError):
                self.m["migrations"][0]["path"] = bad
                self.save()
                engine.plan(self.path)

    def test_invalid_manifests_fail_before_replay(self):
        original = json.dumps(self.m)
        changes = [
            lambda m: m.update(version=True),
            lambda m: m.update(extra="ignored"),
            lambda m: m.update(baselines=[]),
            lambda m: m.update(assertions=[]),
            lambda m: m["assertions"][0].update(sql="select 1; select 2"),
            lambda m: m["assertions"][0].update(equals=True),
            lambda m: m["migrations"].append(dict(m["migrations"][0], id="other")),
            lambda m: m["migrations"][0].update(to=0),
            lambda m: m["baselines"][0].update(id="bad/id"),
            lambda m: m["baselines"][0].update(**{"from": 0}),
            lambda m: m["assertions"].append(m["assertions"][0]),
        ]
        for alter in changes:
            m = json.loads(original)
            alter(m)
            self.path.write_text(json.dumps(m), encoding="utf-8")
            with self.subTest(m=m), self.assertRaises(engine.ConfigError):
                engine.plan(self.path)

    def test_incomplete_sql_detected_precisely(self):
        self.sql.write_text("CREATE TABLE x(a);\n/* skip */\nCREATE TRIGGER t AFTER UPDATE ON x BEGIN",
                            encoding="utf-8")
        with self.assertRaisesRegex(engine.ConfigError, "incomplete SQL at line 3"):
            engine.plan(self.path)

    def test_non_database_and_no_new_source_sidecars(self):
        self.db.write_bytes(b"x" * 4000)
        before = {p.name: p.read_bytes() for p in self.root.iterdir()}
        lane = engine.rehearse(self.path)["runs"][0]
        self.assertEqual(lane["failure"]["phase"], "snapshot")
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.root.iterdir()})


if __name__ == "__main__":
    unittest.main()
