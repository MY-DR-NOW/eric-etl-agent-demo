"""Replay past mornings through Eric's Checker and show its verdicts next to what really happened.

    python tools/replay_mornings.py --events sandbox/audit_copy/events.jsonl --from 2026-11-05 --to 2026-11-09

Reads a local, read-only copy of the file audit's event log (metadata only). Writes a decision log (SQLite) and a
self-contained HTML timeline page under sandbox/replay/. Prints counts and codes only, never file contents.
It does not touch the pipeline, a database or the network.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from watch import decisions, pages  # noqa: E402
from watch.shadow import covered_until, observed_until  # noqa: E402
from watch.checker import COPY_GRACE_MINUTES, Verdict, evaluate, group_by_day, rules_for  # noqa: E402
from watch.events import read_events  # noqa: E402

DEFAULT_AS_OF = "07:00,07:20,08:00,12:00"
POLL_MINUTES = COPY_GRACE_MINUTES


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
    data_end = covered_until(read.events, observed_until(events_path))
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
            waived, cutoff = rules_for(d)
            v = evaluate(days, d, t, waived=waived, cutoff=cutoff)
            verdicts.append(v)
            if conn is not None:
                decisions.record(conn, v, decided_utc=datetime(2000, 1, 1))
        d += timedelta(days=1)
    if conn is not None:
        conn.close()
    return {"read": read, "verdicts": verdicts, "skipped": skipped, "data_end": data_end}


def render_html(result: Dict[str, Any], notes: Dict[str, Any]) -> str:
    verdicts: List[Verdict] = result["verdicts"]
    by_day: Dict[date, List[Verdict]] = {}
    for v in verdicts:
        by_day.setdefault(v.day, []).append(v)
    flagged_early = [
        d for d, vs in by_day.items() if any(v.verdict in ("ANOMALY", "FAIL") and v.as_of < time(8, 0) for v in vs)
    ]
    expected = sorted({v.expected for v in verdicts if v.expected})
    usual = "-" if not expected else (str(expected[0]) if len(expected) == 1 else f"{expected[0]} to {expected[-1]}")
    blocks: List[str] = []
    for d, vs in by_day.items():
        n = notes.get("days", {}).get(d.isoformat(), {})
        slots = "".join(
            "<div class='time'><b>{t}</b> {chip}<div class='small'>{arr} of {exp} usual files in{ready}</div></div>".format(
                t=pages.esc(f"{v.as_of:%H:%M}"),
                chip=pages.verdict_chip(v.verdict),
                arr=v.arrived,
                exp=v.expected,
                ready=pages.esc(f"; all in at {v.ready_at:%H:%M}") if v.ready_at else "",
            )
            for v in vs
        )
        seen: Dict[str, Any] = {}
        for v in vs:
            for f in v.findings:
                if f.level == "INFO":
                    continue
                times, _ = seen.get(f.code, ([], ""))
                seen[f.code] = (times + [f"{v.as_of:%H:%M}"], f.text)
        why = "".join(
            "<li><b>{label}</b> <span class='mute small'>(at {times})</span><br>{text}</li>".format(
                label=pages.esc(pages.code_label(code)), times=pages.esc(", ".join(t)), text=pages.esc(text)
            )
            for code, (t, text) in seen.items()
        )
        ready_times = [v.ready_at for v in vs if v.ready_at]
        real = n.get("real_first_load")
        real_lines: List[str] = []
        if n.get("note"):
            real_lines.append("<li>{}</li>".format(pages.esc(n["note"][:1].upper() + n["note"][1:])))
        if n.get("gate_would_start"):
            real_lines.append(
                "<li>The morning gate (shadow) would have started the load at {} (from the handover notes).</li>".format(
                    pages.esc(n["gate_would_start"])
                )
            )
        if real:
            real_lines.append("<li>The real load started at {}.</li>".format(pages.esc(real)))
            if ready_times:
                gap = _minutes(_parse_time(real)) - _minutes(min(ready_times))
                real_lines.append(
                    "<li>Eric had every usual file by {}, {} minutes {} the real load. (Eric counts all usual files, not only the morning set.)</li>".format(
                        pages.esc(f"{min(ready_times):%H:%M}"),
                        abs(gap),
                        "before" if gap >= 0 else "after the start of",
                    )
                )
        blocks.append(
            "<section class='day'><header><h3>{day}</h3><span class='mute small'>{kind}</span></header>"
            "<div class='times'>{slots}</div>{why}<p class='small'><b>What really happened</b> "
            "<span class='mute'>(typed in from people's notes)</span></p><ul class='why'>{real}</ul></section>".format(
                day=pages.esc(pages.nice_day(d.isoformat())),
                kind=pages.esc("weekend" if d.weekday() >= 5 else "weekday"),
                slots=slots,
                why=("<ul class='why'>" + why + "</ul>") if why else "<p class='small mute'>Nothing unusual found.</p>",
                real="".join(real_lines) or "<li class='mute'>No notes for this day.</li>",
            )
        )
    skipped = result["skipped"]
    body = (
        pages.cards(
            [
                pages.stat(len(by_day), "mornings replayed"),
                pages.stat(len(flagged_early), "flagged before 08:00", "warn"),
                pages.stat(usual, "usual files Eric counts"),
                pages.stat(len(skipped), "check times not judged"),
            ]
        )
        + pages.say(
            "Each card is one morning. The coloured boxes are what Eric said at each check time, using only file names, sizes and times from the file audit.",
            "Under each box is what people really saw. Those notes are typed in by hand; Eric does not read them.",
            "Eric's 'usual files' count is every table that arrived on at least 60% of the last 7 normal days, so it is higher than the audit's own 'usual' number in the notes.",
        )
        + pages.details("What the colours mean", str(pages.legend()))
        + "".join(blocks)
        + (
            str(
                pages.say(
                    "These check times were not judged because the event copy ends earlier: "
                    + ", ".join(skipped)
                    + ".",
                    title="Not judged",
                )
            )
            if skipped
            else ""
        )
    )
    return pages.page(
        "What Eric said each morning, and what really happened",
        "Eric's verdict at 07:00, 07:20, 08:00 and 12:00 for past mornings, next to what people saw.",
        body,
        "replay",
        "Source of the notes: " + str(notes.get("source", "none")) + ".",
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
