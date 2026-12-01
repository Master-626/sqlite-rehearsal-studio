"""The public, machine-readable v1 contract and its zero-dependency reader.

The small validator implements only the JSON Schema keywords used by SCHEMA;
this is deliberately not a general-purpose JSON Schema implementation.
"""
from __future__ import annotations

import math
import re

TXT = {"type": "string"}
INT = {"type": "integer", "minimum": 0}
HASH = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
ID = {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$"}
SCALAR = {"type": ["string", "number", "null"]}


def obj(**fields):
    return {"type": "object", "properties": fields, "required": list(fields)}


def arr(item):
    return {"type": "array", "items": item}


def one(*values):
    return {"enum": list(values)}


def nullable(schema):
    return {"anyOf": [schema, {"type": "null"}]}


CATALOG = obj(type=TXT, name=TXT, table=TXT, sql=nullable(TXT))
STATE = one("passed", "failed")
FAILURE = obj(phase=TXT, message=TXT)
FAILURE["properties"].update(line={**INT, "minimum": 1}, statement={**INT, "minimum": 1}, migration=ID, assertion=ID,
                             sql_sha256=HASH, sqlite_error=TXT)
RUN = obj(**{
    "baseline": ID, "from": INT, "target": INT, "status": STATE, "plan": arr(ID),
    "steps": arr(obj(**{"id": ID, "from": INT, "to": INT, "sha256": HASH,
                        "statements": INT, "status": one("applied", "failed")})),
    "assertions": arr(obj(id=ID, status=STATE, sha256=HASH, expected=SCALAR, actual=SCALAR)),
    "schema_before_sha256": nullable(HASH), "schema_after_sha256": nullable(HASH),
    "schema_diff": obj(added=arr(CATALOG), removed=arr(CATALOG),
                       changed=arr(obj(type=TXT, name=TXT, before=CATALOG, after=CATALOG))),
    "failure": nullable(FAILURE), "rollback": one("not-started", "verified", "unverified", "not-needed"),
    "snapshot": nullable(obj(mode=one("offline-copy"), database_sha256=HASH, database_bytes=INT,
                             wal_sha256=nullable(HASH), wal_bytes=INT, snapshot_sha256=HASH,
                             page_size=INT, page_count=INT)),
})
SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "SQLite Rehearsal Studio · evidence v1",
    **obj(protocol=one("sqlite-rehearsal/v1"), name=TXT, target=INT, plan_sha256=HASH,
          sqlite_version=TXT, status=STATE, runs={**arr(RUN), "minItems": 1},
          convergence=obj(status=one("match", "diverged", "insufficient"),
                          groups=arr(obj(schema_sha256=HASH, baselines=arr(ID))))),
}


def _check(value, spec, key):
    if "anyOf" in spec:
        if value is not None:
            _check(value, spec["anyOf"][0], key)
        return
    if "enum" in spec:
        if value not in spec["enum"]:
            raise ValueError(f"{key}: expected one of {spec['enum']}")
        return
    t = {str: "string", dict: "object", list: "array", int: "integer",
         float: "number", type(None): "null"}.get(type(value), "invalid")
    allowed = spec["type"]
    if isinstance(allowed, str):
        allowed = [allowed]
    if t not in allowed and not (t == "integer" and "number" in allowed):
        raise ValueError(f"{key}: expected {' or '.join(allowed)}")
    if t == "object":
        for field in spec.get("required", []):
            if field not in value:
                raise ValueError(f"{key}: missing {field}")
        for field, sub in spec.get("properties", {}).items():
            if field in value:
                _check(value[field], sub, f"{key}.{field}")
    elif t == "array":
        if len(value) < spec.get("minItems", 0):
            raise ValueError(f"{key}: empty list")
        for i, child in enumerate(value):
            _check(child, spec["items"], f"{key}[{i}]")
    elif t == "string" and "pattern" in spec and not re.fullmatch(spec["pattern"], value):
        raise ValueError(f"{key}: malformed identifier or digest")
    elif (t == "integer" and "minimum" in spec and value < spec["minimum"]
          or t == "number" and not math.isfinite(value)):
        raise ValueError(f"{key}: invalid number")


def validate_report(report):
    """Reject structurally invalid v1 evidence and inconsistent matrix verdicts."""
    _check(report, SCHEMA, "report")
    ids = set()
    groups = {}
    for run in report["runs"]:
        name = run["baseline"]
        if name in ids or run["target"] != report["target"]:
            raise ValueError("duplicate baseline or inconsistent target")
        ids.add(name)
        for field in ("steps", "assertions"):
            if len({s["id"] for s in run[field]}) != len(run[field]):
                raise ValueError(f"{name}: duplicate {field} id")
        if run["status"] == "passed":
            if (run["failure"] is not None or run["rollback"] != "not-needed"
                    or not run["snapshot"] or not run["schema_before_sha256"] or not run["schema_after_sha256"]
                    or not run["assertions"] or any(a["status"] != "passed" or a["expected"] != a["actual"] for a in run["assertions"])
                    or [s["id"] for s in run["steps"]] != run["plan"]
                    or any(s["status"] != "applied" for s in run["steps"])):
                raise ValueError(f"{name}: inconsistent passing evidence")
            pos = run["from"]
            for step in run["steps"]:
                if step["from"] != pos or step["to"] <= pos or step["statements"] < 1:
                    raise ValueError(f"{name}: inconsistent version route")
                pos = step["to"]
            if pos != run["target"]:
                raise ValueError(f"{name}: incomplete version route")
            groups.setdefault(run["schema_after_sha256"], set()).add(name)
        elif run["failure"] is None:
            raise ValueError(f"{name}: failed baseline without location")
    actual = report["convergence"]
    group_map = {g["schema_sha256"]: set(g["baselines"]) for g in actual["groups"]}
    convergence = ("diverged" if len(groups) > 1 else
                   "match" if sum(map(len, groups.values())) >= 2 else "insufficient")
    if (group_map != groups or len(group_map) != len(actual["groups"])
            or any(len(g["baselines"]) != len(set(g["baselines"])) for g in actual["groups"])
            or actual["status"] != convergence):
        raise ValueError("inconsistent convergence groups")
    passing = all(r["status"] == "passed" for r in report["runs"]) and convergence != "diverged"
    if passing != (report["status"] == "passed"):
        raise ValueError("inconsistent matrix verdict")
