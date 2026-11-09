"""Replay past mornings through Eric's Checker and show its verdicts next to what really happened.

    python tools/replay_mornings.py --events sandbox/audit_copy/events.jsonl --from 2026-11-05 --to 2026-11-09

Reads a local, read-only copy of the file audit's event log (metadata only). Writes a decision log (SQLite) and a
self-contained HTML timeline page under sandbox/replay/. Prints counts and codes only, never file contents.
It does not touch the pipeline, a database or the network.
"""

from __future__ import annotations

import argparse
import html
import json
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from watch import decisions  # noqa: E402
from watch.checker import Verdict, evaluate, group_by_day  # noqa: E402
from watch.events import read_events  # noqa: E402

DEFAULT_AS_OF = "07:00,07:20,08:00,12:00"
POLL_MINUTES = 5  # the audit polls about every 5 minutes, so its copy can end up to this long before its file time


def _parse_time(text: str) -> time:
    h, m = text.strip().split(":")
    return time(int(h), int(m))


def _minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def replay(
    events_path: Path, first: date, last: date, as_of: Sequence[time], db_path: Optional[Path]
) -> Dict[str, Any]:
    read = read_events(events_path)
    days = group_by_day(read.events)
    data_end = max(e.ts for e in read.events) if read.events else None
    conn = decisions.open_log(str(db_path)) if db_path else None
    verdicts: List[Verdict] = []
    skipped: List[str] = []
    d = first
    while d <= last:
        for t in as_of:
            moment = datetime.combine(d, t)
            if data_end is not None and moment > data_end + timedelta(minutes=POLL_MINUTES):
                skipped.append(f"{d.isoformat()} {t:%H:%M}")  # the copy has no events this late: do not guess
                continue
            v = evaluate(days, d, t)
            verdicts.append(v)
            if conn is not None:
                decisions.record(conn, v, decided_utc=datetime(2000, 1, 1))
        d += timedelta(days=1)
    if conn is not None:
        conn.close()
    return {"read": read, "verdicts": verdicts, "skipped": skipped, "data_end": data_end}


_COLOUR = {"PASS": "#1a7f37", "WAIT": "#6e7781", "ANOMALY": "#9a6700", "FAIL": "#cf222e"}


def render_html(result: Dict[str, Any], notes: Dict[str, Any]) -> str:
    rows: List[str] = []
    for v in result["verdicts"]:
        n = notes.get("days", {}).get(v.day.isoformat(), {})
        ready = f"{v.ready_at:%H:%M}" if v.ready_at else ""
        real = n.get("real_first_load") or ""
        gap = ""
        if v.ready_at and real:
            gap = f"{_minutes(_parse_time(real)) - _minutes(v.ready_at)} min between ready and real load"
        found = (
            "<br>".join(html.escape(f"{f.level}: {f.text}") for f in v.findings if f.level != "INFO")
            or "nothing unusual"
        )
        rows.append(
            "<tr><td>{day} {dow}</td><td>{asof}</td><td><b style='color:{col}'>{verdict}</b></td>"
            "<td>{arr} / {exp}</td><td>{ready}</td><td>{found}</td><td>{note}</td><td>{gap}</td></tr>".format(
                day=v.day.isoformat(),
                dow=v.day.strftime("%a"),
                asof=f"{v.as_of:%H:%M}",
                col=_COLOUR[v.verdict],
                verdict=v.verdict,
                arr=v.arrived,
                exp=v.expected,
                ready=ready,
                found=found,
                note=html.escape(n.get("note", "")),
                gap=html.escape(gap),
            )
        )
    skipped = ""
    if result["skipped"]:
        skipped = (
            "<p>Not judged (the copy has no events that late): " + html.escape(", ".join(result["skipped"])) + "</p>"
        )
    return (
        "<!doctype html><meta charset='utf-8'><title>Eric replay</title>"
        "<style>body{font:14px Segoe UI,Arial,sans-serif;margin:24px;color:#1f2328}"
        "table{border-collapse:collapse}td,th{border:1px solid #d0d7de;padding:6px 8px;vertical-align:top;text-align:left}"
        "th{background:#f6f8fa}</style>"
        "<h1>Eric replay: file arrivals, mornings in MST</h1>"
        "<p>Eric's verdict at each time, computed from file-audit metadata only (names, sizes, times). "
        "The notes column is what people observed (" + html.escape(str(notes.get("source", ""))) + ")</p>"
        "<table><tr><th>Day</th><th>As of</th><th>Eric says</th><th>Usual files in</th><th>All in at</th>"
        "<th>Why</th><th>What really happened</th><th>Wait before the real load</th></tr>"
        + "".join(rows)
        + "</table>"
        + skipped
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--events", type=Path, default=ROOT / "sandbox" / "audit_copy" / "events.jsonl")
    ap.add_argument("--from", dest="first", required=True)
    ap.add_argument("--to", dest="last", required=True)
    ap.add_argument("--as-of", default=DEFAULT_AS_OF, help="comma-separated HH:MM times, MST")
    ap.add_argument("--out", type=Path, default=ROOT / "sandbox" / "replay")
    ap.add_argument("--notes", type=Path, default=ROOT / "tools" / "replay_annotations.json")
    args = ap.parse_args(argv)

    if not args.events.exists():
        print("event copy not found: " + str(args.events))
        return 2
    first, last = date.fromisoformat(args.first), date.fromisoformat(args.last)
    as_of = [_parse_time(x) for x in args.as_of.split(",")]
    args.out.mkdir(parents=True, exist_ok=True)
    db = args.out / "decisions.db"
    if db.exists():
        db.unlink()  # a replay always starts a fresh log
    result = replay(args.events, first, last, as_of, db)
    notes = json.loads(args.notes.read_text(encoding="utf-8")) if args.notes.exists() else {}
    page = args.out / "replay.html"
    page.write_text(render_html(result, notes), encoding="utf-8")

    r = result["read"]
    print(f"read {r.lines} lines: {len(r.events)} kept, refused {sum(r.refused.values())} {r.refused or ''}")
    print("fields ignored (not kept): " + ", ".join(r.dropped_fields))
    for v in result["verdicts"]:
        print(
            f"{v.day} {v.day:%a} {v.as_of:%H:%M} {v.verdict:8} {v.arrived:>3}/{v.expected:<3} "
            f"ready={v.ready_at.strftime('%H:%M') if v.ready_at else '--'} {','.join(v.codes())}"
        )
    for s in result["skipped"]:
        print("not judged (copy ends earlier): " + s)
    print(f"decision log: {db}\nreplay page: {page}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
