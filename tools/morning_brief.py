"""The morning brief: one plain message for one day and check time, built from the latest audit copy. Sends nothing.

    python tools/morning_brief.py                         # today at 08:00, latest copy
    python tools/morning_brief.py --day 2026-11-13 --at 12:00

What it says: the verdict in plain words, how many usual files are in, each problem with its tables, whether the same problem was
seen on an earlier day (and what a person recorded then), what Eric would propose (never carried out) and what a person should do.
If the copy does not cover the check time yet, it says so instead of guessing. Writes sandbox/brief/brief_YYYY-MM-DD_HHMM.txt.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from watch import memory, operator, outcomes, pages, shadow  # noqa: E402
from watch.checker import COPY_GRACE_MINUTES, Verdict, evaluate, group_by_day, rules_for  # noqa: E402
from tools.shadow_day import load_list  # noqa: E402
from watch.events import Event, read_events  # noqa: E402
from watch.loads import Load, add_to  # noqa: E402

TODO = {
    "PASS": "Nothing to do.",
    "WAIT": "Nothing to do yet. Eric checks again at the next check time.",
    "ANOMALY": "Take a look at the items above when you can.",
    "FAIL": "Act now on the items above.",
}


def _when(d: date) -> str:
    return f"{d:%a} {d.day} {d:%b %Y}"


def build_brief(
    events: Sequence[Event],
    day: date,
    at: time,
    seen: Optional[datetime] = None,
    recorded: Optional[Dict[str, Dict[str, Any]]] = None,
    loads: Optional[Sequence[Load]] = None,
    loads_reach: Optional[datetime] = None,
) -> str:
    covered = shadow.covered_until(events, seen)
    moment = datetime.combine(day, at)
    head = f"Eric morning brief - {_when(day)}, {at:%H:%M} MST"
    days = group_by_day(events)
    if covered is None or moment > covered + timedelta(minutes=COPY_GRACE_MINUTES) or day not in days:
        until = f"{covered:%Y-%m-%d %H:%M}" if covered else "nothing"
        return f"{head}\nNot judged yet: the audit copy covers until {until}. Take a newer copy and run again.\n"
    waived, cutoff = rules_for(day)
    v: Verdict = evaluate(days, day, at, waived=waived, cutoff=cutoff)
    if loads is not None:
        v = add_to(v, days[day], loads, loads_reach)
    word, meaning = pages.VERDICT_WORDS[v.verdict]
    lines: List[str] = [head, f"{word}: {meaning}"]
    ready = f" All were in by {v.ready_at:%H:%M}." if v.ready_at else ""
    lines.append(f"{v.arrived} of {v.expected} usual files are in.{ready}")
    problems = [f for f in v.findings if f.level != "INFO"]
    recalls = memory.seen_before(days, v, recorded)
    if problems:
        lines.append("")
        lines.append("Problems:")
        for f in problems:
            lines.append(f"- {pages.code_label(f.code)}: {f.text}")
            for r in recalls.get(f.code, []):
                lines.append(f"    {memory.recall_text(r)}")
    notes = [f for f in v.findings if f.level == "INFO"]
    if notes:
        lines.append("")
        lines.append("Notes:")
        for f in notes:
            lines.append(f"- {pages.code_label(f.code)}: {f.text}")
    props = operator.propose(v, operator.load_playbook())
    if props:
        lines.append("")
        lines.append("Eric would propose (not carried out; a person decides):")
        for p in props:
            lines.append(f"- {p.action} for {pages.code_label(p.code)} ({pages.RISK_WORDS.get(p.risk, p.risk)})")
    lines.append("")
    lines.append("What to do: " + TODO[v.verdict])
    return "\n".join(lines) + "\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--day", default=date.today().isoformat())
    ap.add_argument("--at", default="08:00")
    ap.add_argument("--events", type=Path)
    ap.add_argument("--out", type=Path, default=ROOT / "sandbox" / "brief")
    args = ap.parse_args(argv)
    copy = args.events or shadow.latest_copy(ROOT / "sandbox" / "audit_copy")
    if copy is None or not copy.exists():
        print("no audit copy found; run tools/refresh_audit_copy.py first")
        return 2
    h, m = args.at.split(":")
    day, at = date.fromisoformat(args.day), time(int(h), int(m))
    recorded = outcomes.latest_by_day(ROOT / "sandbox" / "shadow" / "outcomes.jsonl")
    loads, reach = load_list(ROOT / "sandbox" / "load_copy")
    text = build_brief(read_events(copy).events, day, at, shadow.observed_until(copy), recorded, loads, reach)
    args.out.mkdir(parents=True, exist_ok=True)
    target = args.out / f"brief_{day.isoformat()}_{at:%H%M}.txt"
    target.write_text(text, encoding="utf-8")
    print(text, end="")
    print(f"saved {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
