"""Align two complete evidence packets by baseline and named check, not row position."""
from __future__ import annotations

import json

from .protocol import validate_report


def compare(before: dict, after: dict) -> dict:
    """Return a field-level change ledger. Identical means identical recorded evidence,
    not identical row data or equivalent SQL. Unknown additive v1 fields are included.
    """
    validate_report(before)
    validate_report(after)
    missing = object()
    changes = []

    def walk(a, b, lane, path):
        if a is missing or b is missing:
            changes.append({"baseline": lane, "field": path, "op": "add" if a is missing else "remove",
                            "before": None if a is missing else a, "after": None if b is missing else b})
        elif isinstance(a, dict) and isinstance(b, dict):
            for k in sorted(a.keys() | b.keys()):
                # Escape punctuation in future extension keys; a literal key
                # named "convergence.groups" must not alias the nested v1 field.
                if not k.isidentifier():
                    field = f"{path}[{json.dumps(k, ensure_ascii=False)}]"
                else:
                    field = f"{path}.{k}" if path else k
                walk(a.get(k, missing), b.get(k, missing), lane, field)
        elif lane is not None and path == "assertions" and isinstance(a, list) and isinstance(b, list):
            aa, bb = ({s["id"]: s for s in vals} for vals in (a, b))
            for check in sorted(aa.keys() | bb.keys()):
                walk(aa.get(check, missing), bb.get(check, missing), lane, f"assertions[{check}]")
        elif lane is None and path == "convergence.groups":
            def normalized(groups):
                return {g["schema_sha256"]: {**g, "baselines": sorted(g["baselines"])} for g in groups}
            walk(normalized(a), normalized(b), lane, "convergence.by_schema")
        elif type(a) is not type(b) or json.dumps(a, sort_keys=True) != json.dumps(b, sort_keys=True):
            changes.append({"baseline": lane, "field": path, "op": "replace", "before": a, "after": b})

    walk({k: v for k, v in before.items() if k != "runs"},
         {k: v for k, v in after.items() if k != "runs"}, None, "")
    left, right = ({r["baseline"]: r for r in report["runs"]} for report in (before, after))
    for lane in sorted(left.keys() | right.keys()):
        walk(left.get(lane, missing), right.get(lane, missing), lane, "" if lane in left and lane in right else "lane")
    return {"protocol": "sqlite-rehearsal/compare-v1", "status": "changed" if changes else "identical",
            "summary": {"changes": len(changes), "before_baselines": len(left), "after_baselines": len(right)},
            "changes": changes}
