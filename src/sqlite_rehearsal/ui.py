"""Render captured evidence as standalone HTML. No JS, server, forms or network."""

from collections import Counter
from html import escape
import json


from .protocol import validate_report


def h(value):
    return escape(str(value), quote=True)


def _literal(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)


def _short(value):
    field_names = {"sql_sha256": "SQL SHA-256", "plan_sha256": "Plan SHA-256",
                   "wal_sha256": "WAL SHA-256", "snapshot_sha256": "Snapshot SHA-256",
                   "database_sha256": "Database SHA-256", "wal_bytes": "WAL bytes",
                   "sqlite_version": "SQLite version", "sqlite_error": "SQLite error"}
    if value in field_names:
        return field_names[value]
    return str(value).replace("_", " ").capitalize()


def _badge(status):
    if status in ("passed", "applied"):
        cls, icon = "ok", "✓"
    elif status == "failed":
        cls, icon = "bad", "×"
    else:
        cls, icon = "neutral", "•"
    return f'<span class="badge {cls}"><span aria-hidden="true">{icon}</span> {h(_short(status))}</span>'


def _map(runs, target):
    """Draw the actual source-version fan-in; each line represents one baseline."""
    rows = runs[:4]
    ns = len(rows)
    svg = []
    for i, row in enumerate(rows):
        y = 24 + (0 if ns == 1 else 92 * i / (ns - 1))
        if ns == 1:
            y = 70
        passed = row["status"] == "passed"
        color = "#91edcc" if passed else "#ffb5be"
        dash = "" if passed else ' stroke-dasharray="4 4"'
        svg.append(f'<path d="M 62 {y} H 99 C 131 {y} 132 70 168 70 H 214" fill="none" stroke="{color}" stroke-width="2"{dash}/>'
                   f'<circle cx="62" cy="{y}" r="4" fill="{color}"/><text x="48" y="{y+4}" text-anchor="end">v{h(row["from"])}</text>')
    svg.append(f'<rect x="209" y="51" width="72" height="38" rx="10" fill="#f2f1ff"/><text x="245" y="75" text-anchor="middle" style="fill:#302674;font-weight:750">v{h(target)}</text>')
    note = f"{ns} of {len(runs)} paths shown" if len(runs) > ns else "Source versions to target"
    return (f'<figure class="map"><svg viewBox="0 0 298 139" width="298" height="139" aria-hidden="true">{"".join(svg)}</svg>'
            f'<figcaption>{h(note)}</figcaption></figure>')


def _matrix(data):
    rows = []
    for i, r in enumerate(data["runs"], 1):
        assertions = r["assertions"]
        n = sum(a.get("status") == "passed" for a in assertions)
        # A failed early route does not imply that its remaining checks ran.
        measured = f"{n} / {len(assertions)} passed" if assertions else "None recorded"
        steps = len(r["plan"])
        rows.append(f'<tr><th scope="row"><a href="#run-{i}">{h(r["baseline"])}</a></th>'
                    f'<td><span class="vp">v{h(r["from"])} <span aria-label="to">→</span> v{h(data["target"])}</span></td>'
                    f'<td>{steps}</td><td>{h(measured)}</td><td>{_badge(r["status"])}</td></tr>')
    return ('<div class="matrix-scroll" role="region" aria-label="Baseline matrix" tabindex="0"><table class="matrix"><thead><tr>'
            '<th>Baseline</th><th>Version path</th><th>Scripts planned</th><th>Assertions recorded</th><th>Result</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')


def _failure(data):
    if not data:
        return ""
    extras = []
    for k, v in data.items():
        if k not in ("phase", "message") and v is not None:
            extras.append(f'<li><b>{h(_short(k))}</b> <code>{h(v)}</code></li>')
    return (f'<aside class="failure"><h4>Failure at {h(data.get("phase", "unknown phase"))}</h4>'
            f'<p>{h(data.get("message", "No message recorded."))}</p><ul>{"".join(extras)}</ul></aside>')


def _steps(row):
    done = {x["id"]: x for x in row["steps"]}
    if not row["plan"]:
        return '<p class="hint">Already at target. No migration planned.</p>'
    items = []
    for i, name in enumerate(row["plan"], 1):
        step = done.get(name)
        detail = "Not reached" if step is None else f'v{step.get("from", "?")} → v{step.get("to", "?")} · {step.get("statements", 0)} statement(s)'
        state = "not reached" if step is None else step.get("status", "recorded")
        items.append(f'<li><span class="seq">{i:02d}</span><div><strong>{h(name)}</strong><small>{h(detail)}</small></div>{_badge(state)}</li>')
    return f'<ol class="steps">{"".join(items)}</ol>'


def _checks(row):
    items = []
    for check in row["assertions"]:
        actual = _literal(check["actual"]) if "actual" in check else "not recorded"
        expected = _literal(check["expected"]) if "expected" in check else "not recorded"
        items.append(f'<li><div><strong>{h(check["id"])}</strong><small>Expected <code>{h(expected)}</code> · Observed <code>{h(actual)}</code></small></div>{_badge(check.get("status", "recorded"))}</li>')
    return f'<ul class="checks">{"".join(items)}</ul>' if items else '<p class="hint">No assertion results recorded.</p>'


def _diff(diff):
    items = []
    for group in ("added", "removed", "changed"):
        for obj in (diff or {}).get(group, []):
            if group == "changed":
                definitions = [("Before", obj.get("before")), ("After", obj.get("after"))]
            else:
                definitions = [("Definition", obj)]
            sql = ""
            for label, definition in definitions:
                if isinstance(definition, dict) and definition.get("sql") is not None:
                    sql += f'<small>{label}</small><pre>{h(definition["sql"])}</pre>'
            items.append(f'<details class="schema-row"><summary><span class="action">{group.title()}</span> <code>{h(obj.get("name", "?"))}</code> <span class="kind">{h(obj.get("type", ""))}</span></summary>{sql}</details>')
    return "".join(items) if items else '<p class="hint">No schema changes recorded.</p>'


def _proof(obj):
    if not obj:
        return '<p class="hint">No snapshot metadata recorded.</p>'
    return '<dl class="proof-list">' + "".join(
        f'<div><dt>{h(_short(k))}</dt><dd><code>{h(v) if v is not None else "—"}</code></dd></div>'
        for k, v in obj.items()) + '</dl>'


def _trace(row, i, opened):
    rollback = row.get("rollback", "not recorded")
    explanation = {"verified": "Transaction ended; schema and user_version restored on the working copy.",
                   "unverified": "Could not verify rollback on the working copy.",
                   "not-started": "The managed transaction did not start.",
                   "not-needed": "The working copy committed successfully."}.get(rollback, "")
    return (f'<details class="trace"{" open" if opened else ""}><summary>'
            f'<span class="seq">{i:02d}</span><span class="trace-name">{h(row["baseline"])}</span>{_badge(row["status"])}<span class="twist" aria-hidden="true">⌄</span></summary>'
            f'<div class="trace-body" id="run-{i}">{_failure(row.get("failure"))}<div class="two"><section><h4>Replay sequence</h4>{_steps(row)}</section>'
            f'<section><h4>Named assertions</h4>{_checks(row)}</section></div>'
            f'<section class="evidence-block"><h4>Schema changes</h4><p class="hint">Candidate schema before commit or rollback.</p>{_diff(row.get("schema_diff"))}</section>'
            f'<section class="rollback"><strong>Rollback</strong><code>{h(rollback)}</code><small>{h(explanation)}</small></section>'
            f'<details class="snapshot"><summary>Snapshot identity and size</summary>{_proof(row.get("snapshot"))}</details></div></details>')


# Static CSS only; even report strings containing HTML cannot introduce markup.
_STYLE = """
:root{color-scheme:light;--ink:#1c253b;--muted:#526078;--rule:#d8dde7;--paper:#fff;--violet:#4a3aaa;--base:#f5f6fb;--pass:#0d624f;--fail:#962d42;--mono:Consolas,'Liberation Mono',monospace}
*{box-sizing:border-box}html{scroll-padding-top:1rem}body{margin:0;background:var(--base);color:var(--ink);font:15px/1.5 'Segoe UI',Arial,sans-serif;overflow-wrap:anywhere}
a{color:var(--violet);text-underline-offset:3px}a:focus-visible,summary:focus-visible,[tabindex]:focus-visible{outline:3px solid #4778c0;outline-offset:3px}main{max-width:1176px;margin:auto;padding:0 38px 50px}.bar{background:white;border-bottom:1px solid var(--rule)}.bar-in{max-width:1176px;margin:auto;padding:16px 38px;display:flex;align-items:center;justify-content:space-between;gap:16px}.brand{display:flex;align-items:center;gap:12px;font-weight:700;letter-spacing:-.02em;font-size:17px}.brand svg{flex:none}nav{display:flex;gap:23px}nav a{font-size:13px;color:#43506a;text-decoration:none}nav a:hover{text-decoration:underline}
.hero{background:#403394;color:#fff;display:grid;grid-template-columns:minmax(0,1fr) 284px;align-items:center;gap:24px;border-radius:18px;padding:32px 40px;margin:32px 0 0;overflow:hidden;position:relative}
.hero h1{font-size:clamp(32px,4.05vw,57px);line-height:1.06;margin:9px 0 14px;letter-spacing:-.05em;font-weight:650}.hero p{margin:0;color:#edebff;font-size:16px}.hero .kicker{color:#d5cff9;font-size:13px}.map{border-left:1px solid #7368b7;padding-left:22px;margin:0;text-align:center}.map svg{width:100%;height:auto;display:block}.map text{fill:#fff;font:16px var(--mono)}.map figcaption{font-size:12px;color:#e4defb}
.strip{display:flex;align-items:center;flex-wrap:wrap;gap:8px 15px;background:#fff;border:1px solid var(--rule);border-radius:12px;padding:12px 18px;margin:12px 0 30px;font-size:14px}.strip .meta{margin-left:auto;font-family:var(--mono);font-size:12px;color:var(--muted)}.strip strong{font-weight:650}
.badge{display:inline-flex;align-items:center;gap:6px;white-space:nowrap;font:600 12px/1.4 'Segoe UI',Arial,sans-serif;padding:3px 9px;border-radius:100px}.badge.ok{color:var(--pass);background:#d9f3e8}.badge.bad{color:var(--fail);background:#ffe1e5}.badge.neutral{background:#edf0f6;color:#46536c}
h2,h3,h4{line-height:1.25}h2{font-size:25px;font-weight:650;letter-spacing:-.035em;margin:0}h4{font-size:15px;margin:0 0 11px;font-weight:650}.section-title{display:flex;align-items:baseline;justify-content:space-between;gap:16px;margin:27px 0 12px}.section-title p{margin:0;color:var(--muted);font-size:13px}
.matrix-scroll{overflow-x:auto;border:1px solid var(--rule);border-radius:13px;background:#fff}.matrix{border-collapse:collapse;width:100%;text-align:left;font-size:14px}.matrix thead{background:#eaeef6;color:#49566f;font-size:12px;white-space:nowrap}.matrix th,.matrix td{padding:12px 16px}.matrix tbody tr+tr{border-top:1px solid var(--rule)}.matrix th{font-weight:600}.matrix tbody th a{text-decoration:none}.matrix tbody th a:hover{text-decoration:underline}.vp{font-family:var(--mono);white-space:nowrap;font-size:13px}.vp span{color:#68758b}
.trace{border:1px solid var(--rule);border-radius:13px;margin:8px 0;background:var(--paper);overflow:hidden;scroll-margin:1rem}.trace>summary{display:flex;align-items:center;gap:14px;padding:14px 18px;list-style:none}.trace summary, .schema-row summary,.snapshot summary{cursor:pointer}.trace>summary::-webkit-details-marker{display:none}.trace[open]>summary{border-bottom:1px solid var(--rule)}.trace-name{font-weight:650;font-size:16px}.trace>summary>.badge{margin-left:auto}.seq{color:#6856ac;background:#eae7f9;font:600 12px var(--mono);padding:5px 6px;border-radius:5px;align-self:center}.twist{color:var(--muted);font-size:18px}.trace[open]>summary .twist{transform:rotate(180deg)}.trace-body{padding:20px}.two{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:28px}.steps,.checks{list-style:none;padding:0;margin:0}.steps li,.checks li{display:flex;gap:9px;align-items:flex-start;padding:8px 0;border-top:1px solid #e5e7ef}.steps strong,.checks strong{font-size:13px}.steps .badge,.checks .badge{margin-left:auto}.steps .seq{background:#f1f1f7;color:#68728b}.steps small,.checks small,small,.kind,.hint{font-size:12px;color:var(--muted)}.steps small,.checks small{display:block;margin-top:2px}.hint{margin:6px 0}.evidence-block{margin:19px 0}.schema-row{font-size:13px;border-top:1px solid #e5e7ef;padding:6px 0}.action{font-size:11px;font-weight:600;color:#4b428e;margin-right:5px}.kind{margin-left:5px}.schema-row small{display:block;margin-top:5px}pre{padding:10px;background:#f1f2f7;color:#302758;border-radius:5px;white-space:pre-wrap;word-break:break-word;margin:4px 0}pre,code{font:12px/1.5 var(--mono)}.rollback,.snapshot{font-size:13px;padding:9px 0;border-top:1px solid var(--rule)}.rollback strong{margin-right:14px}.proof-list{margin:6px 0}.proof-list>div{display:grid;grid-template-columns:minmax(105px,1fr) 3fr;gap:12px;padding:6px 0;border-bottom:1px solid #e5e7ef}.proof-list dt{color:var(--muted);font-size:12px}.proof-list dd{margin:0;overflow-wrap:anywhere}.failure{padding:13px 16px;background:#fff0f2;color:#6f2436;border-left:4px solid #b7455b;border-radius:6px;margin:0 0 18px}.failure h4,.failure p{margin:0 0 4px}.failure ul{display:flex;gap:1px 14px;flex-wrap:wrap;list-style:none;padding:0;margin:0;font-size:12px}.failure p{font-size:14px}.proof-card{padding:14px 18px;background:white;border:1px solid var(--rule);border-radius:12px}footer{margin:17px 0;color:var(--muted);font-size:12px}
.convergence{font-size:12px}.schema-label{margin:16px 0 3px}.group-list{margin:8px 0 0;padding-left:18px;font-size:13px}.group-list code{display:block;color:var(--muted);overflow-wrap:anywhere}
@media(max-width:760px){main,.bar-in{padding-left:16px;padding-right:16px}.hero{margin-top:18px;padding:26px 22px;grid-template-columns:minmax(0,1fr) 135px;gap:10px}.map{padding-left:8px}.map figcaption{font-size:10px}.two{grid-template-columns:1fr;gap:16px}.matrix th,.matrix td{padding:10px}.section-title{align-items:start;flex-direction:column;gap:3px}.bar-in{flex-wrap:wrap}.strip .meta{margin-left:0}.trace-body{padding:13px}.trace>summary{padding:12px;gap:8px}.matrix{min-width:600px}}
.rollback small{display:block;margin:3px 0}
@media(max-width:620px){.matrix{min-width:0}.matrix th:nth-child(3),.matrix td:nth-child(3),.matrix th:nth-child(4),.matrix td:nth-child(4){display:none}}
@media(max-width:480px){.brand{font-size:15px}.bar-in{gap:8px}nav{gap:12px}.hero{grid-template-columns:1fr}.map{display:none}.trace-name{font-size:14px}.bar-in nav a{font-size:12px}.strip{padding:10px}.proof-list>div{grid-template-columns:1fr;gap:2px}}
@media print{body,main{background:white;padding:0}.bar-in{padding:7px 0}nav,.map{display:none}.hero{display:block;margin:10px 0;color:black;background:white;border:1px solid;padding:16px}.hero p,.hero .kicker{color:black}.matrix-scroll{overflow:visible}.matrix{min-width:0}.trace{break-inside:avoid}.section-title{margin-top:10px}}
"""


def render_report(data):
    validate_report(data)
    runs = data["runs"]
    counts = Counter(r["status"] for r in runs)
    failed = counts["failed"]
    first = next((i for i, r in enumerate(runs, 1) if r["status"] == "failed"), 1)
    name = h(data["name"])
    target = h(data["target"])
    overview = (f'{failed} of {len(runs)} baselines {"needs" if failed == 1 else "need"} attention.' if failed else
                f'All {len(runs)} upgrade paths reached their target.' if len(runs) != 1 else 'The upgrade path reached its target.')
    convergence = data["convergence"]["status"]
    if convergence == "diverged":
        overview = f'Target schemas differ across {len(data["convergence"]["groups"])} groups of passing baselines.'
    schema_summary = {"match": "Target schemas match", "diverged": "Target schemas differ",
                      "insufficient": "Not enough passing baselines to compare schemas"}[convergence]
    groups = "".join(f'<li><strong>{h(", ".join(g["baselines"]))}</strong> <code>{h(g["schema_sha256"])}</code></li>'
                     for g in data["convergence"]["groups"])
    trace_html = "".join(_trace(r, i, i == first or r["status"] == "failed") for i, r in enumerate(runs, 1))
    metadata = {k: data[k] for k in ("protocol", "plan_sha256", "sqlite_version") if k in data}
    logo = ('<svg width="31" height="31" viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="8" fill="#493aa6"/>'
            '<path d="M7 8h4c5 0 5 8 10 8h4M7 16h18M7 24h4c5 0 5-8 10-8" stroke="#fff" fill="none" stroke-width="2"/>'
            '<circle cx="24" cy="16" r="2.5" fill="#91edcc"/></svg>')
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{name} | SQLite Rehearsal Studio</title><style>{_STYLE}</style></head>
<body><header class="bar"><div class="bar-in"><div class="brand">{logo} SQLite Rehearsal Studio</div>
<nav aria-label="Report sections"><a href="#matrix">Matrix</a><a href="#traces">Traces</a><a href="#proof">Evidence</a></nav></div></header>
<main><header class="hero"><div><p class="kicker">Migration rehearsal / Target v{target}</p><h1>{name}</h1><p>{overview}</p></div>
{_map(runs, data["target"])}</header>
<div class="strip">{_badge(data["status"])}<strong>{counts["passed"]} {"baseline" if counts["passed"] == 1 else "baselines"} passed</strong><span>{failed} failed</span>
<a class="convergence" href="#proof">{h(schema_summary)}</a><span class="meta">SQLite {h(data.get("sqlite_version", "version not recorded"))}</span></div>
<section id="matrix"><div class="section-title"><h2>Upgrade matrix</h2><p>Each baseline gets its own working copy.</p></div>{_matrix(data)}</section>
<section id="traces"><div class="section-title"><h2>Replay traces</h2><p>Inspect statement counts, assertions and schema changes.</p></div>{trace_html}</section>
<section id="proof"><div class="section-title"><h2>Evidence identity</h2></div><div class="proof-card">{_proof(metadata)}<h4 class="schema-label">{h(schema_summary)}</h4><p class="hint">The v{target} schema digest for each group of passing baselines.</p><ul class="group-list">{groups or "<li>No passing baselines.</li>"}</ul></div></section>
<footer>Standalone report. No database connection or network access. Review SQL and captured values before sharing.</footer></main></body></html>
"""
