"""Offline SQLite migration rehearsal. Only use trusted SQL and quiescent inputs.

The caller owns quiescence. No SQLite connection ever targets the input database:
even WAL shared-memory indexes are rebuilt under a private temporary directory.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import tempfile
import time
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path
from typing import Any

PROTOCOL = "sqlite-rehearsal/v1"
_MAX_TEXT = 1_048_576
_CHUNK = 1_048_576
_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}\Z")


class ConfigError(ValueError):
    """The local project cannot be planned."""


class _RunError(Exception):
    """A structured, baseline-local failure."""


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _signature(value: Any) -> str:
    return _digest(json.dumps(value, sort_keys=True, separators=(",", ":"),
                              ensure_ascii=False, allow_nan=False).encode())


def _read_text(path: Path) -> bytes:
    try:
        with path.open("rb") as handle:
            data = handle.read(_MAX_TEXT + 1)
    except OSError as exc:
        raise ConfigError(f"cannot read {path.name}: {exc.strerror}") from None
    if len(data) > _MAX_TEXT:
        raise ConfigError(f"{path.name} exceeds the 1 MiB input limit")
    return data


def _object(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ConfigError(f"duplicate JSON key: {k}")
        result[k] = v
    return result


def _keys(obj, wanted, context):
    if not isinstance(obj, dict) or set(obj) != set(wanted.split()):
        raise ConfigError(f"{context} requires exactly these keys: {wanted}")


def _identifier(value, label):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ConfigError(f"{label} must be a portable identifier (1–96 characters)")
    return value


def _version(value):
    if type(value) is not int or not 0 <= value <= 2_147_483_647:
        raise ConfigError("versions must be nonnegative 32-bit integers")
    return value


def _items(manifest, key):
    rows = manifest[key]
    if not isinstance(rows, list) or len(rows) > 256 or (key == "baselines" and not rows):
        raise ConfigError(f"invalid {key} list (maximum 256 entries; at least one baseline)")
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ConfigError(f"invalid {key} entry")
        identifier = _identifier(row.get("id"), f"{key} id")
        if identifier in seen:
            raise ConfigError(f"duplicate {key} id: {identifier}")
        seen.add(identifier)
        yield row


def _path(root, value):
    if (not isinstance(value, str) or not value or "\x00" in value or "\\" in value
            or ":" in value or Path(value).is_absolute() or ".." in Path(value).parts):
        raise ConfigError("input paths must be portable, relative local paths without '..'")
    candidate = (root / value).resolve()
    if not candidate.is_relative_to(root) or not candidate.is_file():
        raise ConfigError(f"input is missing or outside project: {value}")
    return candidate


def _statements(sql):
    """Locate statements with SQLite's own trigger-aware completion plus a quote scanner."""
    if "\x00" in sql:
        raise ConfigError("NUL in SQL")
    i = 0
    start = None
    state = None
    lines = [0]
    lines.extend(i + 1 for i, c in enumerate(sql) if c == "\n")
    from bisect import bisect_right
    while i < len(sql):
        c, pair = sql[i], sql[i:i + 2]
        if state == "--":
            if c == "\n":
                state = None
        elif state == "/*":
            if pair == "*/":
                state = None
                i += 1
        elif state is not None:
            if c == state:
                if state != "]" and i + 1 < len(sql) and sql[i + 1] == c:
                    i += 1
                else:
                    state = None
        elif pair in ("--", "/*"):
            state = pair
            i += 1
        # SQLite does not treat all Python/Unicode whitespace as SQL whitespace.
        # Keep other characters (e.g. NBSP and vertical tab) for SQLite to reject.
        elif start is None and c in " \t\n\r\f;":
            pass
        else:
            if start is None:
                start = i
            if c in "'\"`[":
                state = "]" if c == "[" else c
            elif c == ";" and sqlite3.complete_statement(sql[start:i + 1]):
                yield bisect_right(lines, start), sql[start:i + 1]
                start = None
        i += 1
    if start is not None:
        tail = sql[start:]
        if not sqlite3.complete_statement(tail + "\n;"):
            raise ConfigError(f"incomplete SQL at line {bisect_right(lines, start)}")
        yield bisect_right(lines, start), tail
    elif state == "/*":
        raise ConfigError("unterminated SQL block comment")


def _select_lanes(lanes, baseline_ids):
    if baseline_ids is None:
        return lanes
    if isinstance(baseline_ids, (str, bytes)):
        raise ConfigError("baseline_ids must be a nonempty iterable of baseline IDs")
    try:
        requested = iter(baseline_ids)
    except TypeError:
        raise ConfigError("baseline_ids must be a nonempty iterable of baseline IDs") from None
    selected = {_identifier(value, "selected baseline id") for value in requested}
    if not selected:
        raise ConfigError("select at least one baseline")
    unknown = selected - {lane["id"] for lane in lanes}
    if unknown:
        raise ConfigError(f"unknown baseline id(s): {', '.join(sorted(unknown))}")
    return [lane for lane in lanes if lane["id"] in selected]


def _load(manifest_path, *, baseline_ids=None):
    manifest_path = Path(manifest_path).resolve()
    root = manifest_path.parent
    try:
        m = json.loads(_read_text(manifest_path).decode("utf-8-sig"), object_pairs_hook=_object)
    except (ValueError, RecursionError) as exc:
        raise ConfigError(f"invalid JSON manifest: {exc}") from None
    _keys(m, "version name target baselines migrations assertions", "manifest")
    if type(m["version"]) is not int or m["version"] != 1:
        raise ConfigError("unsupported manifest version")
    if not isinstance(m["name"], str) or not 1 <= len(m["name"].strip()) <= 160:
        raise ConfigError("name must contain 1–160 characters")
    target = _version(m["target"])
    edges, scripts, migrations = {}, {}, []
    for row in _items(m, "migrations"):
        _keys(row, "id from to path", "migration")
        start, end = _version(row["from"]), _version(row["to"])
        if end <= start or start in edges or end > target:
            raise ConfigError("migration graph must have unique forward edges within target")
        data = _read_text(_path(root, row["path"]))
        try:
            statements = list(_statements(data.decode("utf-8-sig")))
        except UnicodeDecodeError:
            raise ConfigError(f"migration {row['id']} is not UTF-8") from None
        if not statements:
            raise ConfigError(f"empty migration: {row['id']}")
        meta = {**row, "sha256": _digest(data), "statements": len(statements)}
        edges[start] = meta
        migrations.append(meta)
        scripts[row["id"]] = statements
    lanes = []
    for row in _items(m, "baselines"):
        _keys(row, "id from path", "baseline")
        _path(root, row["path"])
        pos, itinerary = _version(row["from"]), []
        while pos != target:
            if pos not in edges:
                raise ConfigError(f"no route from version {pos} for baseline {row['id']}")
            edge = edges[pos]
            itinerary.append(edge["id"])
            pos = edge["to"]
        lanes.append({**row, "plan": itinerary})
    checks = []
    for row in _items(m, "assertions"):
        _keys(row, "id sql equals", "assertion")
        value = row["equals"]
        if not (value is None or type(value) in (int, float, str)) or (
                isinstance(value, float) and not math.isfinite(value)):
            raise ConfigError("equals must be a finite number, text or null (use 0/1 for SQLite booleans)")
        if not isinstance(row["sql"], str) or len(list(_statements(row["sql"]))) != 1:
            raise ConfigError(f"assertion {row['id']} must contain one SQL statement")
        checks.append({**row, "sha256": _digest(row["sql"].encode())})
    if not checks:
        raise ConfigError("at least one named assertion is required")
    # Validate the complete manifest before limiting execution. Filtering here
    # also commits the chosen lanes to the existing plan fingerprint.
    lanes = _select_lanes(lanes, baseline_ids)
    summary = {"protocol": PROTOCOL, "name": m["name"], "target": target, "baselines": lanes,
               "migrations": migrations, "assertions": [r["id"] for r in checks]}
    summary["plan_sha256"] = _signature({"plan": summary, "checks": [
        {k: r[k] for k in ("id", "equals", "sha256")} for r in checks]})
    return root, summary, scripts, checks


def plan(manifest_path: str | Path, *, baseline_ids: Iterable[str] | None = None) -> dict:
    """Validate the full graph and list selected lanes without opening SQLite.

    Omit baseline_ids for every lane. Explicit selections must be nonempty and
    use known IDs; duplicates are collapsed and manifest order is preserved.
    """
    return _load(manifest_path, baseline_ids=baseline_ids)[1]


def _check_time(deadline):
    if time.monotonic() > deadline:
        raise _RunError("baseline time budget exceeded")


def _stream(path, deadline, copy=None):
    h = hashlib.sha256()
    n = 0
    with path.open("rb") as handle:
        while True:
            _check_time(deadline)
            data = handle.read(_CHUNK)
            if not data:
                break
            h.update(data)
            n += len(data)
            if copy:
                copy.write(data)
    return h.hexdigest(), n


def _side(path, suffix):
    sibling = path.with_name(path.name + suffix)
    if sibling.is_symlink() or (sibling.exists() and not sibling.is_file()):
        raise _RunError(f"unexpected source sidecar type ({suffix})")
    return sibling


def _no_journal(path):
    journal = _side(path, "-journal")
    if journal.exists() and journal.stat().st_size:
        raise _RunError("nonempty rollback journal: close/recover the input with its owner first")


def _capture(path, directory, deadline):
    # Do not use immutable=1: that can ignore WAL; even mode=ro may touch source -shm.
    staging = directory / "captured.sqlite"
    dest = directory / "candidate.sqlite"
    _no_journal(path)
    wal = _side(path, "-wal")
    active_wal = wal.is_file()
    with staging.open("xb") as out:
        main_hash, size = _stream(path, deadline, out)
    if size < 100:
        raise _RunError("source is not a populated SQLite database")
    wal_hash, wal_size = None, 0
    if active_wal:
        with (directory / "captured.sqlite-wal").open("xb") as out:
            wal_hash, wal_size = _stream(wal, deadline, out)
    # A drift check is not an atomic filesystem snapshot: the caller must stop writers.
    if (_stream(path, deadline)[0] != main_hash or wal.is_file() != active_wal
            or (active_wal and _stream(wal, deadline)[0] != wal_hash)):
        raise _RunError("source drift during copy; provide a quiescent export")
    _no_journal(path)
    with closing(sqlite3.connect(staging)) as captured, closing(sqlite3.connect(dest)) as candidate:
        captured.backup(candidate, pages=128, progress=lambda *_: _check_time(deadline))
        if candidate.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
            raise _RunError("could not normalize candidate journal mode")
        pages = candidate.execute("PRAGMA page_count").fetchone()[0]
        page_size = candidate.execute("PRAGMA page_size").fetchone()[0]
    normalized, _ = _stream(dest, deadline)
    return dest, {"mode": "offline-copy", "database_sha256": main_hash, "database_bytes": size,
                  "wal_sha256": wal_hash, "wal_bytes": wal_size, "snapshot_sha256": normalized,
                  "page_count": pages, "page_size": page_size}


def _catalog(db):
    q = """SELECT type, name, tbl_name, sql FROM main.sqlite_schema
           WHERE substr(lower(name), 1, 7) != 'sqlite_' ORDER BY type, name"""
    return [dict(zip(("type", "name", "table", "sql"), row)) for row in db.execute(q)]


def _diff(left, right):
    a = {(o["type"], o["name"]): o for o in left}
    b = {(o["type"], o["name"]): o for o in right}
    return {"added": [b[k] for k in sorted(b.keys() - a.keys())],
            "removed": [a[k] for k in sorted(a.keys() - b.keys())],
            "changed": [{"type": k[0], "name": k[1], "before": a[k], "after": b[k]}
                        for k in sorted(a.keys() & b.keys()) if a[k] != b[k]]}


def _guard(readonly):
    # Guardrails against accidental scope/transaction changes by a trusted developer;
    # not a security sandbox. No extension loading or network fetch functionality.
    forbidden = {sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH, sqlite3.SQLITE_TRANSACTION,
                 sqlite3.SQLITE_SAVEPOINT, sqlite3.SQLITE_PRAGMA,
                 sqlite3.SQLITE_CREATE_VTABLE, sqlite3.SQLITE_DROP_VTABLE}
    allowed_read = {sqlite3.SQLITE_READ, sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION,
                    sqlite3.SQLITE_RECURSIVE}

    def authorize(code, one, two, dbname, trigger):
        if readonly and code == sqlite3.SQLITE_PRAGMA:
            # Table-valued PRAGMAs used by explicit named integrity checks are reads.
            # Do not allow writable PRAGMAs merely because they also have a getter.
            if (one or "").lower() in {"foreign_key_check", "integrity_check", "quick_check",
                                       "table_info", "table_xinfo", "index_list", "index_info",
                                       "index_xinfo", "foreign_key_list"}:
                return sqlite3.SQLITE_OK
        temp_catalog = (one in ("sqlite_temp_master", "sqlite_temp_schema") and
                        code in (sqlite3.SQLITE_READ, sqlite3.SQLITE_UPDATE))
        # ALTER TABLE rewrites temp schema references, even with no temp tables.
        if (code in forbidden or (dbname == "temp" and not temp_catalog) or
                (code == sqlite3.SQLITE_FUNCTION and (two or "").lower() == "load_extension")
                or (readonly and code not in allowed_read)):
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    return authorize


def _actual(value):
    if isinstance(value, bytes):
        raise _RunError("scalar assertion returned a BLOB; project a text digest/number instead")
    if isinstance(value, str) and len(value.encode()) > 4096:
        raise _RunError("scalar assertion text exceeds 4096 bytes")
    if isinstance(value, float) and not math.isfinite(value):
        raise _RunError("scalar assertion returned a non-finite number")
    return value


def _failure(exc, location):
    # SQLite errors concern only the private database; do not serialize filesystem paths.
    message = exc.strerror if isinstance(exc, OSError) else str(exc)
    if isinstance(exc, sqlite3.OperationalError) and str(exc).lower() == "interrupted":
        message = "baseline time budget exceeded (SQLite interrupted)"
    payload = {**location, "message": message}
    if getattr(exc, "sqlite_errorname", None):
        payload["sqlite_error"] = exc.sqlite_errorname
    return payload


def _lane(root, p, edges, scripts, checks, lane, seconds, directory):
    deadline = time.monotonic() + seconds
    run = {"baseline": lane["id"], "from": lane["from"], "target": p["target"],
           "status": "failed", "plan": lane["plan"], "steps": [], "assertions": [],
           "schema_diff": _diff([], []), "schema_before_sha256": None, "schema_after_sha256": None,
           "failure": None, "snapshot": None, "rollback": "not-started"}
    where = {"phase": "snapshot"}
    db, before, began = None, None, False
    try:
        target, run["snapshot"] = _capture(_path(root, lane["path"]), directory, deadline)
        where = {"phase": "baseline"}
        db = sqlite3.connect(target, isolation_level=None, cached_statements=0)
        db.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version != lane["from"]:
            raise _RunError(f"baseline user_version {version} does not match declared {lane['from']}")
        before = _catalog(db)
        run["schema_before_sha256"] = _signature(before)
        db.execute("BEGIN IMMEDIATE")
        began = True
        for key in lane["plan"]:
            step = {**{k: edges[key][k] for k in ("id", "from", "to", "sha256")},
                    "status": "running", "statements": 0}
            run["steps"].append(step)
            db.set_authorizer(_guard(False))
            for index, (line, sql) in enumerate(scripts[key], 1):
                where = {"phase": "migration", "migration": key, "statement": index,
                         "line": line, "sql_sha256": _digest(sql.encode())}
                _check_time(deadline)
                with closing(db.execute(sql)) as cursor:
                    if cursor.description:
                        raise _RunError("migration statements must not return rows (use a named assertion)")
                step["statements"] += 1
                if not db.in_transaction:
                    raise _RunError("migration ended the managed transaction")
            db.set_authorizer(None)
            db.execute(f"PRAGMA user_version={step['to']}")
            step["status"] = "applied"
        for check in checks:
            key = check["id"]
            where = {"phase": "assertion", "assertion": key, "sql_sha256": check["sha256"]}
            row = {"id": key, "expected": check["equals"], "actual": None,
                   "status": "failed", "sha256": check["sha256"]}
            run["assertions"].append(row)
            _check_time(deadline)
            db.set_authorizer(_guard(True))
            with closing(db.execute(check["sql"])) as cursor:
                if not cursor.description or len(cursor.description) != 1:
                    raise _RunError("assertion must return exactly one column")
                records = cursor.fetchmany(2)
                if len(records) != 1:
                    raise _RunError("assertion must return exactly one row")
                row["actual"] = _actual(records[0][0])
            db.set_authorizer(None)
            if row["actual"] != row["expected"]:
                raise _RunError("assertion value mismatch")
            row["status"] = "passed"
        where = {"phase": "commit"}
        after = _catalog(db)
        run["schema_diff"] = _diff(before, after)
        run["schema_after_sha256"] = _signature(after)
        _check_time(deadline)
        db.execute("COMMIT")
        run.update(status="passed", rollback="not-needed")
    except (sqlite3.Error, OSError, _RunError, ConfigError) as exc:
        run["failure"] = _failure(exc, where)
        if db is not None:
            db.set_authorizer(None)
            db.set_progress_handler(None, 0)
            if run["steps"] and run["steps"][-1]["status"] == "running":
                run["steps"][-1]["status"] = "failed"
            if began:
                run["rollback"] = "unverified"
                try:
                    after = _catalog(db)
                    run["schema_after_sha256"] = _signature(after)
                    run["schema_diff"] = _diff(before, after)
                    if db.in_transaction:
                        db.execute("ROLLBACK")
                    if (not db.in_transaction and _catalog(db) == before and
                            db.execute("PRAGMA user_version").fetchone()[0] == version):
                        run["rollback"] = "verified"
                except sqlite3.Error:
                    pass
    finally:
        if db is not None:
            db.close()
    return run


def rehearse(manifest_path: str | Path, *, timeout_seconds: float = 30.0,
             baseline_ids: Iterable[str] | None = None) -> dict:
    """Run selected lanes on private files, returning the stable report used by UI and CI.

    The time budget is cooperative per lane, not a process resource limit. No row
    scans are performed by the evidence collector; developer SQL may scan any data.
    Omit baseline_ids to run every lane. The complete manifest is always validated;
    convergence and the matrix verdict describe only the selected lanes.
    """
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (float, int)) or not (
            math.isfinite(timeout_seconds) and timeout_seconds > 0):
        raise ConfigError("timeout_seconds must be a positive finite number")
    root, p, scripts, checks = _load(manifest_path, baseline_ids=baseline_ids)
    edges = {m["id"]: m for m in p["migrations"]}
    runs = []
    for lane in p["baselines"]:
        with tempfile.TemporaryDirectory(prefix="sqlite-rehearsal-") as temporary:
            runs.append(_lane(root, p, edges, scripts, checks, lane, timeout_seconds, Path(temporary)))
    groups = {}
    for run in runs:
        if run["status"] == "passed":
            groups.setdefault(run["schema_after_sha256"], []).append(run["baseline"])
    convergence = {"status": "diverged" if len(groups) > 1 else
                   "match" if sum(map(len, groups.values())) >= 2 else "insufficient",
                   "groups": [{"schema_sha256": k, "baselines": v} for k, v in sorted(groups.items())]}
    return {**{k: p[k] for k in ("protocol", "name", "target", "plan_sha256")},
            "sqlite_version": sqlite3.sqlite_version, "runs": runs, "convergence": convergence,
            "status": "passed" if all(r["status"] == "passed" for r in runs)
            and convergence["status"] != "diverged" else "failed"}
