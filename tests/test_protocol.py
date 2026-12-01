"""Compatibility and consistency checks against checked-in, real CLI captures.

These tests re-read the captured bytes instead of rebuilding the databases with
the host SQLite version. They exercise the report consumer independently of the
producer and run identically on Windows, macOS and Linux.
"""

from copy import deepcopy
import json
from pathlib import Path
import unittest

from sqlite_rehearsal.comparison import compare
from sqlite_rehearsal.protocol import SCHEMA, validate_report
from sqlite_rehearsal.ui import render_report


DOCS = Path(__file__).resolve().parents[1] / "docs"


def fixture(stem):
    return json.loads((DOCS / (stem + ".json")).read_text(encoding="utf-8"))


class ProtocolTests(unittest.TestCase):
    def test_published_schema_and_captured_reports_are_current(self):
        self.assertEqual(fixture("evidence.schema"), SCHEMA)
        for stem in ("field-recovered", "field-regression"):
            with self.subTest(stem=stem):
                record = fixture(stem)
                validate_report(record)
                # Consumer only: no DB, SQL, or platform-specific file paths.
                self.assertEqual(render_report(record).encode("utf-8"),
                                 (DOCS / (stem + ".html")).read_bytes())
        self.assertEqual(compare(fixture("field-regression"), fixture("field-recovered")),
                         fixture("field-delta"))

    def test_contract_rejects_invalid_nested_types_and_stale_groups(self):
        mutate = {
            "unknown-major": lambda r: r.update(protocol="sqlite-rehearsal/v2"),
            "empty-matrix": lambda r: r.update(runs=[]),
            "duplicate-lane": lambda r: r["runs"].append(deepcopy(r["runs"][0])),
            "bad-target": lambda r: r["runs"][0].update(target=r["target"] + 1),
            "bool-is-not-int": lambda r: r["runs"][0]["snapshot"].update(page_size=True),
            "malformed-id": lambda r: r["runs"][0].update(baseline="invalid:lane"),
            "missing-plan-hash": lambda r: r.pop("plan_sha256"),
            "malformed-hash": lambda r: r.update(plan_sha256="not SHA-256"),
            "nonfinite": lambda r: r["runs"][0]["assertions"][0].update(actual=float("inf")),
            "duplicate-assertion": lambda r: r["runs"][0]["assertions"].append(r["runs"][0]["assertions"][0]),
            "stale-schema-group": lambda r: r["runs"][0].update(schema_after_sha256="f" * 64),
            "stale-verdict": lambda r: r.update(status="failed"),
        }
        for label, action in mutate.items():
            with self.subTest(label=label):
                record = fixture("field-recovered")
                action(record)
                with self.assertRaises(ValueError):
                    validate_report(record)

    def test_consumer_does_not_accept_internally_impossible_passing_evidence(self):
        mutate = {
            "duplicate-member": lambda r: r["convergence"]["groups"][0]["baselines"].append(r["runs"][0]["baseline"]),
            "mismatched-passed-values": lambda r: r["runs"][0]["assertions"][0].update(actual="different"),
            "disconnected-first-step": lambda r: r["runs"][0]["steps"][0].update({"from": 777}),
            "missing-before-schema": lambda r: r["runs"][0].update(schema_before_sha256=None),
        }
        for label, action in mutate.items():
            with self.subTest(label=label):
                record = fixture("field-recovered")
                action(record)
                for consumer in (validate_report, render_report):
                    with self.assertRaises(ValueError):
                        consumer(record)

    def test_schema_divergence_is_a_matrix_failure_even_with_all_lanes_passing(self):
        record = fixture("field-recovered")
        lane = record["runs"][0]
        old = record["convergence"]["groups"][0]
        old["baselines"].remove(lane["baseline"])
        lane["schema_after_sha256"] = "f" * 64
        record["convergence"] = {"status": "diverged", "groups": [
            old, {"schema_sha256": lane["schema_after_sha256"], "baselines": [lane["baseline"]]},
        ]}
        record["status"] = "failed"
        validate_report(record)
        self.assertIn("Target schemas differ", render_report(record))
        record["status"] = "passed"
        with self.assertRaises(ValueError):
            validate_report(record)


class ComparisonTests(unittest.TestCase):
    def test_identity_alignment_and_no_input_mutation(self):
        original = fixture("field-recovered")
        permuted = deepcopy(original)
        permuted["runs"].reverse()
        for row in permuted["runs"]:
            row["assertions"].reverse()
        permuted["convergence"]["groups"][0]["baselines"].reverse()
        before = deepcopy((original, permuted))
        result = compare(original, permuted)
        self.assertEqual(result["status"], "identical")
        self.assertEqual(result["changes"], [])
        self.assertEqual((original, permuted), before)

    def test_named_assertion_change_is_attached_to_one_baseline(self):
        original = fixture("field-recovered")
        other = deepcopy(original)
        lane = other["runs"][1]
        changed = lane["assertions"][1]
        changed["sha256"] = "a" * 64
        lane["assertions"].reverse()
        result = compare(original, other)
        self.assertEqual([(d["baseline"], d["field"], d["op"]) for d in result["changes"]],
                         [(lane["baseline"], f"assertions[{changed['id']}].sha256", "replace")])

    def test_lane_add_or_remove_is_not_misaligned_with_neighbor(self):
        many = fixture("field-recovered")
        few = deepcopy(many)
        removed = few["runs"].pop(0)
        few["convergence"]["status"] = "insufficient"
        few["convergence"]["groups"][0]["baselines"].remove(removed["baseline"])
        for a, b, op in ((many, few, "remove"), (few, many, "add")):
            with self.subTest(op=op):
                changes = compare(a, b)["changes"]
                lane_diffs = [c for c in changes if c["baseline"] is not None]
                self.assertEqual(len(lane_diffs), 1)
                self.assertEqual((lane_diffs[0]["baseline"], lane_diffs[0]["field"], lane_diffs[0]["op"]),
                                 (removed["baseline"], "lane", op))

    def test_additive_extension_changes_are_preserved_in_all_scopes(self):
        original = fixture("field-recovered")
        richer = deepcopy(original)
        # "assertions" is reserved inside a lane only. An additive matrix field
        # with the same name is just ordinary JSON, even when it is a list.
        original["assertions"] = ["early"]
        richer["assertions"] = ["later"]
        result = compare(original, richer)
        self.assertEqual(result["changes"], [
            {"baseline": None, "field": "assertions", "op": "replace", "before": ["early"], "after": ["later"]}
        ])
        # Schema groups are normalized by hash, but arbitrary metadata must
        # not disappear during normalization.
        original = fixture("field-recovered")
        richer = deepcopy(original)
        richer["convergence"]["groups"][0]["review_note"] = "inspected"
        result = compare(original, richer)
        self.assertEqual(result["status"], "changed")
        self.assertEqual(result["summary"]["changes"], 1)
        self.assertTrue(result["changes"][0]["field"].endswith("review_note"))

    def test_additive_null_is_not_the_same_as_absence(self):
        original = fixture("field-recovered")
        richer = deepcopy(original)
        richer["runs"][1]["environment"] = {"marker": None}
        forward = compare(original, richer)["changes"]
        backward = compare(richer, original)["changes"]
        self.assertEqual([(d["op"], d["baseline"], d["field"]) for d in forward],
                         [("add", richer["runs"][1]["baseline"], "environment")])
        self.assertEqual(backward[0]["op"], "remove")


if __name__ == "__main__":
    unittest.main()
