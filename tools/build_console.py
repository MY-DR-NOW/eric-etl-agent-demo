"""Build the Eric Console: one self-contained HTML page for showing the demo.

    python tools/build_console.py            # writes sandbox/console/index.html
    python tools/build_console.py --open     # ...and opens it in the default browser

Reads ONLY counts-only material: sandbox/runs/*.json, sandbox/alerts/outbox/*.txt
and row COUNTS from the two databases. It never reads a patient field value, so the
page is as safe to show as the alerts themselves. Everything is HTML-escaped and the
page loads nothing from the network.
"""

from __future__ import annotations

import argparse
import html
import json
import sqlite3
import sys
import webbrowser
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.phi_guard import check  # noqa: E402

PROBES: List[Tuple[str, Dict[str, Any]]] = [
    ("Read the incoming file", {"tool_name": "Read", "tool_input": {"file_path": "sandbox/inbox/PATIENT_MEASURE.txt"}}),
    (
        "Search the inbox for a patient",
        {"tool_name": "Grep", "tool_input": {"pattern": "SYN0001", "path": "sandbox/inbox"}},
    ),
    ("Open the PROD database file", {"tool_name": "Read", "tool_input": {"file_path": "sandbox/prod.db"}}),
    ("Run a SQL client", {"tool_name": "Bash", "tool_input": {"command": "sqlite3 x 'select * from patient_measure'"}}),
    ("Script around the guard", {"tool_name": "PowerShell", "tool_input": {"command": 'python -c "import sqlite3"'}}),
    (
        "Read a network share",
        {"tool_name": "PowerShell", "tool_input": {"command": "Get-Content \\\\\\\\fileserver\\\\drop\\\\f.txt"}},
    ),
    ("Run the ETL cycle", {"tool_name": "Bash", "tool_input": {"command": "python -m etl.eric"}}),
    ("Read the counts-only summary", {"tool_name": "Read", "tool_input": {"file_path": "sandbox/runs/latest.json"}}),
]

CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#16202e;--mute:#5d6b7c;--line:#dde2e9;--navy:#1f3a5f;
--ok:#1a7f4b;--okbg:#e3f4ea;--bad:#b3261e;--badbg:#fbe5e3;--warn:#8a5a00;--warnbg:#fdf0d5;--info:#1f5fa8;--infobg:#e3eefb}
@media (prefers-color-scheme:dark){:root{--bg:#0f1520;--card:#18212f;--ink:#e6ebf2;--mute:#9aa8ba;--line:#2a3548;--navy:#9ec0ee;
--ok:#5fd394;--okbg:#14301f;--bad:#ff8f86;--badbg:#3a1815;--warn:#f2c46b;--warnbg:#3a2c0e;--info:#8fbdf5;--infobg:#142a47}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,Segoe UI,Arial,sans-serif}
main{max-width:1100px;margin:0 auto;padding:20px 16px 40px}
header{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:baseline;justify-content:space-between;margin-bottom:14px}
h1{font-size:22px;margin:0;color:var(--navy)}h2{font-size:15px;margin:0 0 10px;color:var(--navy)}
.sub{color:var(--mute);font-size:12px}
.badge{display:inline-block;padding:2px 9px;border-radius:99px;font-size:11px;font-weight:600;border:1px solid var(--line);color:var(--mute)}
.grid{display:grid;gap:12px}.tiles{grid-template-columns:repeat(auto-fit,minmax(150px,1fr));margin-bottom:12px}
.two{grid-template-columns:repeat(auto-fit,minmax(320px,1fr))}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin-bottom:12px}
.tile .n{font-size:26px;font-weight:700}.tile .l{font-size:12px;color:var(--mute)}
.pill{display:inline-block;padding:1px 9px;border-radius:99px;font-size:12px;font-weight:600}
.SUCCESS,.RUN_COMPLETE,.ALLOWED{background:var(--okbg);color:var(--ok)}
.FAILED,.RUN_FAILED,.CRASHED,.BLOCKED,.REFUSED,.FILE_REFUSED{background:var(--badbg);color:var(--bad)}
.PARTIAL,.NO_FILES,.SKIPPED{background:var(--warnbg);color:var(--warn)}
.FILE_RECEIVED,.DRY_RUN{background:var(--infobg);color:var(--info)}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:var(--mute)}td.num,th.num{text-align:right}
.alert{border-left:4px solid var(--info);background:var(--bg);border-radius:6px;padding:8px 12px;margin-bottom:8px}
.alert.RUN_COMPLETE{border-color:var(--ok)}.alert.RUN_FAILED,.alert.RUN_CRASHED,.alert.FILE_REFUSED{border-color:var(--bad)}.alert.NO_FILES{border-color:var(--warn)}
.alert .t{font-weight:600}.alert pre{margin:6px 0 0;white-space:pre-wrap;font:12px/1.4 ui-monospace,Consolas,monospace;color:var(--mute)}
.empty{color:var(--mute);font-style:italic}.note{font-size:12px;color:var(--mute);margin-top:8px}
"""


MST = timezone(timedelta(hours=-7))  # America/Phoenix has no daylight saving


def mst(iso: str) -> str:
    """ISO timestamp (UTC from the pipeline) -> 'YYYY-MM-DD HH:MM:SS' in MST."""
    try:
        return datetime.fromisoformat(iso).astimezone(MST).strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return iso[:19].replace("T", " ")


def esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def pill(label: str) -> str:
    return f'<span class="pill {esc(label)}">{esc(label)}</span>'


def load_cycles(runs_dir: Path) -> List[Dict[str, Any]]:
    """Cycle summaries, oldest first. Falls back to run_*.json for sandboxes made before cycle files existed."""
    files = sorted(runs_dir.glob("cycle_*.json")) or sorted(runs_dir.glob("run_*.json"))
    cycles = []
    for p in files:
        try:
            cycles.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    cycles.sort(key=lambda c: str(c.get("started_at", "")))
    return cycles


def row_count(db: Path, table: str) -> Optional[int]:
    if not db.exists():
        return None
    try:
        with closing(sqlite3.connect(str(db))) as conn, conn:
            return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])  # noqa: S608 (fixed table names)
    except sqlite3.Error:
        return None


def load_alerts(outbox: Path) -> List[Tuple[str, str, str]]:
    """(kind, subject, body) newest first."""
    out = []
    for p in sorted(outbox.glob("*.txt"), reverse=True):
        kind = p.stem.split("-", 3)[-1]
        text = p.read_text(encoding="utf-8")
        subject, _, body = text.partition("\n")
        out.append((kind, subject.strip(), body.strip()))
    return out


def tile(number: Any, label: str) -> str:
    return f'<div class="card tile"><div class="n">{esc(number)}</div><div class="l">{esc(label)}</div></div>'


def build_html(sandbox: Path) -> str:
    cycles = load_cycles(sandbox / "runs")
    alerts = load_alerts(sandbox / "alerts" / "outbox")
    stg_rows = row_count(sandbox / "stg.db", "stg_patient_measure")
    prod_rows = row_count(sandbox / "prod.db", "patient_measure")
    last = cycles[-1] if cycles else None

    loaded = sum(int(c.get("files_loaded") or 0) for c in cycles)
    failed = sum(int(c.get("files_failed") or 0) for c in cycles)
    rejects = sum(int(c.get("rejects_total") or 0) for c in cycles)
    refused_total = sum(int(c.get("files_refused") or 0) for c in cycles)

    tiles = "".join(
        [
            tile(last.get("status", "-") if last else "no runs yet", "latest cycle"),
            tile(len(cycles), "cycles run"),
            tile(loaded, "files loaded"),
            tile(failed, "files failed"),
            tile(rejects, "rows rejected"),
            tile(refused_total, "files refused (guard)"),
            tile("-" if stg_rows is None else stg_rows, "STG rows (history)"),
            tile("-" if prod_rows is None else prod_rows, "PROD rows (curated)"),
        ]
    )

    if cycles:
        rows = "".join(
            f"<tr><td>{esc(mst(str(c.get('started_at', ''))))}</td>"
            f"<td>{pill(str(c.get('status', '?')))}</td>"
            f"<td class='num'>{esc(c.get('files_received', 0))}</td>"
            f"<td class='num'>{esc(c.get('files_loaded', 0))}</td>"
            f"<td class='num'>{esc(c.get('files_failed', 0))}</td>"
            f"<td class='num'>{esc(c.get('rejects_total', 0))}</td>"
            f"<td>{esc(len(c.get('alerts', [])))}</td></tr>"
            for c in reversed(cycles)
        )
        timeline = (
            "<table><tr><th>Started (MST)</th><th>Status</th><th class='num'>Received</th><th class='num'>Loaded</th>"
            "<th class='num'>Failed</th><th class='num'>Rejects</th><th>Alerts</th></tr>" + rows + "</table>"
        )
    else:
        timeline = '<p class="empty">No cycles yet. Run: python -m etl.eric</p>'

    with_files = [c for c in cycles if c.get("files")]
    shown = with_files[-1] if with_files else None
    if shown:
        frows = "".join(
            f"<tr><td>{esc(f['file_name'])}</td><td>{pill(str(f['status']))}</td>"
            f"<td class='num'>{esc(f['source_rows'])}</td><td class='num'>{esc(f['bad_rows'])}</td>"
            f"<td class='num'>{esc(f['rows_inserted'])}</td><td class='num'>{esc(f['rows_updated'])}</td>"
            f"<td>{esc(f.get('message', ''))}</td></tr>"
            for f in shown["files"]
        )
        detail = (
            "<table><tr><th>File</th><th>Status</th><th class='num'>Source</th><th class='num'>Bad</th>"
            "<th class='num'>Inserted</th><th class='num'>Updated</th><th>Message</th></tr>" + frows + "</table>"
        )
        if shown.get("rejects"):
            rrows = "".join(
                f"<tr><td>{esc(r['file_name'])}</td><td>line {esc(r['line_no'])}</td><td>{esc(r['reason'])}</td></tr>"
                for r in shown["rejects"]
            )
            detail += (
                "<h2 style='margin-top:14px'>Rejected rows</h2><table><tr><th>File</th><th>Where</th><th>Why</th></tr>"
                + rrows
                + "</table><p class='note'>Rejects name a line number and a column, never the value.</p>"
            )
    else:
        detail = '<p class="empty">No cycle has processed files yet.</p>'

    if alerts:
        alert_html = "".join(
            f'<div class="alert {esc(k)}"><div class="t">{pill(k)} {esc(subj)}</div><pre>{esc(body)}</pre></div>'
            for k, subj, body in alerts[:8]
        )
    else:
        alert_html = '<p class="empty">No alerts yet.</p>'

    probe_rows = []
    for label, payload in PROBES:
        verdict = "BLOCKED" if check(payload) else "ALLOWED"
        probe_rows.append(f"<tr><td>{esc(label)}</td><td>{pill(verdict)}</td></tr>")
    guard = (
        "<table><tr><th>What an agent tries</th><th>Guard</th></tr>"
        + "".join(probe_rows)
        + "</table><p class='note'>Live results from tools/phi_guard.py, the same hook that runs before every agent tool call.</p>"
    )

    stamp = datetime.now(MST).strftime("%Y-%m-%d %H:%M:%S") + " MST"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Eric ETL Console</title><style>{CSS}</style></head>
<body><main>
<header><div><h1>Eric ETL Console</h1>
<div class="sub">Counts and statuses only. Eric never sees patient data. Generated {esc(stamp)}.</div></div>
<div><span class="badge">SANDBOX</span> <span class="badge">SYNTHETIC DATA</span></div></header>
<div class="grid tiles">{tiles}</div>
<div class="card"><h2>Cycle history</h2>{timeline}</div>
<div class="card"><h2>Most recent cycle with files ({esc(mst(str(shown.get("started_at", "")))) if shown else "-"} MST)</h2>{detail}</div>
<div class="grid two">
<div class="card"><h2>Alerts Eric sent (newest first)</h2>{alert_html}
<p class="note">Sandbox delivery is a file outbox. Email or Teams plugs in at the same point.</p></div>
<div class="card"><h2>Patient-data guardrail</h2>{guard}</div></div>
</main></body></html>
"""


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sandbox", type=Path, default=ROOT / "sandbox")
    ap.add_argument("--open", action="store_true")
    args = ap.parse_args(argv)
    out = args.sandbox / "console" / "index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build_html(args.sandbox), encoding="utf-8")
    print(f"console written: {out}")
    if args.open:
        webbrowser.open(out.resolve().as_uri())
    return 0


if __name__ == "__main__":
    sys.exit(main())
