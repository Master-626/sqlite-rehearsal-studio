"""The offline command line. All file destinations are create-only."""

import argparse
import json
import sys
from contextlib import ExitStack
from pathlib import Path

from . import __version__, engine
from .ui import render_report, validate_report


class InputError(ValueError):
    """The command cannot safely read or produce the requested file."""


def _object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise InputError(f"duplicate JSON property: {key}")
        obj[key] = value
    return obj


def _reject_constant(value):
    raise InputError(f"not a JSON number: {value}")


def _load(path):
    with path.open("r", encoding="utf-8-sig") as stream:
        data = json.load(stream, object_pairs_hook=_object, parse_constant=_reject_constant)
    validate_report(data)
    return data


def _json(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n"


def _write_new(files):
    """Reserve every output exclusively before writing; clean up on failure."""
    opened = []
    finished = False
    try:
        with ExitStack() as stack:
            for path, kind, content in files:
                extensions = {".json"} if kind == "JSON" else {".html", ".htm"}
                if path.suffix.lower() not in extensions or ":" in path.name:
                    raise InputError(f"{kind} destination must end in {' or '.join(sorted(extensions))}: {path}")
                # 'x' maps to O_CREAT | O_EXCL: also refuses dangling/final symlinks.
                try:
                    handle = stack.enter_context(path.open("x", encoding="utf-8", newline="\n"))
                except FileExistsError:
                    raise InputError(f"destination already exists; choose a fresh path: {path}") from None
                opened.append((path, handle, content))
            for _, handle, content in opened:
                handle.write(content)
        finished = True
    finally:
        if not finished:
            for path, _, _ in opened:
                try:
                    path.unlink()
                except OSError:
                    pass


def _parser():
    parser = argparse.ArgumentParser(
        prog="sqlite-rehearsal-studio",
        description="Rehearse trusted local migrations against independent copies of offline SQLite fixtures.",
        epilog="Evidence is local and can contain SQL and assertion values. Inspect it before sharing.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subs = parser.add_subparsers(dest="command", required=True)
    plan = subs.add_parser("plan", help="resolve the version matrix without executing SQL")
    plan.add_argument("manifest", type=Path)
    plan.add_argument("--json", type=Path, help="save the plan as a new .json file (default: standard output)")
    run = subs.add_parser("run", help="replay the matrix and emit machine-readable evidence")
    run.add_argument("manifest", type=Path)
    run.add_argument("--json", type=Path, required=True, help="new evidence .json file")
    run.add_argument("--html", type=Path, help="also create a standalone HTML report")
    run.add_argument("--timeout", type=float, default=30.0, metavar="SECONDS",
                     help="cooperative per-baseline budget (default: 30 seconds)")
    for command in (plan, run):
        command.add_argument("--baseline", dest="baseline_ids", action="append", metavar="ID",
                             help="select a baseline by ID; repeat for more (default: all baselines)")
    report = subs.add_parser("report", help="render existing evidence without opening any database")
    report.add_argument("evidence", type=Path)
    report.add_argument("--html", type=Path, required=True, help="new standalone HTML file")
    compare = subs.add_parser("compare", help="compare two captured evidence files")
    compare.add_argument("before", type=Path)
    compare.add_argument("after", type=Path)
    compare.add_argument("--json", type=Path, help="save the differences as new JSON (default: standard output)")
    return parser


def _run(args):
    if args.command == "report":
        _write_new([(args.html, "HTML", render_report(_load(args.evidence)))])
        print(f"Offline report: {args.html}")
        return 0

    if args.command == "plan":
        result = engine.plan(args.manifest, baseline_ids=args.baseline_ids)
        code = 0
    elif args.command == "compare":
        from .comparison import compare
        result = compare(_load(args.before), _load(args.after))
        code = 0 if result["status"] == "identical" else 1
    else:
        result = engine.rehearse(args.manifest, timeout_seconds=args.timeout,
                                 baseline_ids=args.baseline_ids)
        validate_report(result)
        files = [(args.json, "JSON", _json(result))]
        if args.html:
            files.append((args.html, "HTML", render_report(result)))
        _write_new(files)
        results = result["runs"]
        count = sum(row["status"] == "passed" for row in results)
        print(f"{result['name']}: {result['status']} ({count}/{len(results)} baselines passed)")
        for row in results:
            if row["status"] == "failed":
                failure = row.get("failure") or {}
                print(f"  {row['baseline']}: {failure.get('phase', 'unknown')}: {failure.get('message', 'inspect evidence')}")
        print(f"Evidence: {args.json}")
        if args.html:
            print(f"Offline report: {args.html}")
        return 0 if result["status"] == "passed" else 1

    payload = _json(result)
    if args.json:
        _write_new([(args.json, "JSON", payload)])
        print(f"{args.command.capitalize()}: {args.json}")
    else:
        sys.stdout.write(payload)
    return code


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        return _run(args)
    except (ValueError, engine.ConfigError, OSError, RecursionError) as exc:
        print(f"sqlite-rehearsal-studio: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
