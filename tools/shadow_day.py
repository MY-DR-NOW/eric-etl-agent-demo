"""Shadow mode for one morning: judge it from the latest audit copy and store one record. Acts on nothing.

    python tools/shadow_day.py                       # today, latest copy in sandbox/audit_copy, template writer only
    python tools/shadow_day.py --day 2026-11-12 --writers template,deepseek
    python tools/shadow_day.py --also-yesterday      # also judge the day before, which finishes once the copy covers it

Run it after the last check time (12:00 by default, so about 12:10), after tools/refresh_audit_copy.py. It runs the Checker at 07:00,
07:20, 08:00 and 12:00, lets the Operator propose (logged, never carried out) and lets each writer describe the result, then
appends a record to sandbox/shadow/days.jsonl. Prints counts and verdicts only. Times the copy does not cover are not judged and
the day is marked incomplete.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.write_reports import make_writers  # noqa: E402
from watch import decisions, operator, shadow  # noqa: E402
from watch.checker import Verdict  # noqa: E402
from watch.events import read_events  # noqa: E402
from watch.loads import Load, load_covered, read_loads  # noqa: E402
from watch.providers import Writer  # noqa: E402
from watch.report import build_payload  # noqa: E402
from watch.reporter import write_report  # noqa: E402


def _parse_times(text: str) -> List[time]:
    out = []
    for part in text.split(","):
        h, m = part.strip().split(":")
        out.append(time(int(h), int(m)))
    return out


def load_list(folder: Path) -> Tuple[Optional[List[Load]], Optional[datetime]]:
    """The newest load list copy and how far it reaches, or (None, None) when there is none (loads are then not judged)."""
    copy = shadow.latest_copy(folder, "loads")
    if copy is None:
        return None, None
    loads, _, _ = read_loads(copy)
    return loads, load_covered(loads, shadow.observed_until(copy))


def run_day(
    events_path: Path,
    day: date,
    as_of_times: Sequence[time],
    writers: Sequence[Writer],
    out: Path,
    now: datetime,
) -> shadow.DayRecord:
    read = read_events(events_path)
    loads, loads_covered = load_list(ROOT / "sandbox" / "load_copy")
    judged = shadow.judge_day(
        read.events, day, as_of_times, seen=shadow.observed_until(events_path), loads=loads, loads_covered=loads_covered
    )
    verdicts: List[Verdict] = judged["verdicts"]
    out.mkdir(parents=True, exist_ok=True)
    playbook = operator.load_playbook()
    conn = decisions.open_log(str(out / "decisions.db"))
    proposals = 0
    reports: Dict[str, Dict[str, int]] = {}
    payload_log = out / "payloads.jsonl"
    for w in writers:
        reports[w.name] = {"reports": 0, "own_pass": 0, "tokens_in": 0, "tokens_out": 0}
    for v in verdicts:
        decisions.record(conn, v, now)
        for p in operator.propose(v, playbook, start_no=proposals + 1):
            decisions.record_proposal(conn, p, now)
            proposals += 1
        payload = build_payload(v)
        for w in writers:
            before_in, before_out = getattr(w, "tokens_in", 0), getattr(w, "tokens_out", 0)
            r = write_report(payload, w, payload_log)
            c = reports[w.name]
            c["reports"] += 1
            c["own_pass"] += 0 if r.fell_back else 1
            c["tokens_in"] += getattr(w, "tokens_in", 0) - before_in
            c["tokens_out"] += getattr(w, "tokens_out", 0) - before_out
    conn.close()
    rec = shadow.make_record(
        day, verdicts, judged["unjudged"], events_path.name, shadow.sha256_file(events_path), now, proposals, reports
    )
    with open(str(out / "days.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(shadow.asdict_record(rec), sort_keys=True) + "\n")
    return rec


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--day", default=date.today().isoformat())
    ap.add_argument("--events", type=Path)
    ap.add_argument(
        "--also-yesterday",
        action="store_true",
        help="also judge the day before --day (skipped if the copy has no events that day)",
    )
    ap.add_argument("--writers", default="template")
    ap.add_argument("--as-of", default=",".join(f"{t:%H:%M}" for t in shadow.DEFAULT_AS_OF))
    ap.add_argument("--out", type=Path, default=ROOT / "sandbox" / "shadow")
    args = ap.parse_args(argv)

    events = args.events or shadow.latest_copy(ROOT / "sandbox" / "audit_copy")
    if events is None or not events.exists():
        print("no audit copy found; run tools/refresh_audit_copy.py first")
        return 2
    writers = [w for w in make_writers([x.strip() for x in args.writers.split(",") if x.strip()])]
    usable = [w for w in writers if w.available()]
    for w in writers:
        if w not in usable:
            print(f"writer {w.name} skipped: no key set")
    today = date.fromisoformat(args.day)
    to_run = [today]
    if args.also_yesterday:
        yesterday = today - timedelta(days=1)
        if yesterday in {e.ts.date() for e in read_events(events).events}:
            to_run.insert(0, yesterday)
        else:
            print(f"{yesterday} skipped: the copy has no events that day")
    for d in to_run:
        rec = run_day(events, d, _parse_times(args.as_of), usable, args.out, datetime.utcnow())
        for r in rec.results:
            print(f"{rec.day} {r.as_of} {r.verdict:8} {r.arrived}/{r.expected} {','.join(r.codes)}")
        for t in rec.unjudged:
            print(f"{rec.day} {t} not judged (copy {events.name} ends earlier)")
        print(
            f"day {'complete' if rec.complete else 'INCOMPLETE'}; worst {rec.worst}; first flag {rec.first_flag or 'none'}; "
            f"{rec.proposals} proposal(s) logged, none carried out"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
