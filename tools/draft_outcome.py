"""Draft the day's outcome from Eric's own record so recording it is one line to confirm.

    python tools/draft_outcome.py                    # today
    python tools/draft_outcome.py --day 2026-11-24
    python tools/draft_outcome.py --missing          # every day since the last recorded outcome that still has none

Prints what Eric saw and one ready-to-run record_outcome command. Nothing is saved: you read it, change it if what really happened was
different, and run it. Eric's own verdict is a starting point, not the truth, so a day Eric called quiet is drafted as "no problem"
only with a reminder to check. A day already recorded is shown, not redrafted.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from watch import outcomes, shadow  # noqa: E402


def latest_record(path: Path, day: str) -> Optional[Dict[str, Any]]:
    rec: Optional[Dict[str, Any]] = None
    if not path.exists():
        return None
    for raw in path.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(raw)
        except ValueError:
            continue
        if isinstance(r, dict) and r.get("day") == day:
            rec = r
    return rec


def draft(rec: Optional[Dict[str, Any]], existing: Optional[Dict[str, Any]], day: str) -> str:
    if existing is not None:
        return (
            f"{day} is already recorded: problem={'yes' if existing['real_problem'] else 'no'}, "
            f"touches={existing['touches']}. Nothing to draft."
        )
    if rec is None:
        return f"No shadow record for {day} yet. Run the daily task first."
    flagged = rec["worst"] in shadow.ALARM
    first = rec.get("first_flag")
    seen = (
        f"Eric's view: worst {rec['worst']}"
        + (f", first flag {first}" if first else ", no flag")
        + ("" if rec["complete"] else " (day not finished: the copy did not cover every check time)")
    )
    note = "Eric flagged it" + (f" at {first}" if first else "") if flagged else "Eric raised no flag"
    cmd = f'python tools\\record_outcome.py --day {day} --problem {"yes" if flagged else "no"} --note "{note}"'
    ask = (
        "Confirm that something really was wrong, or change --problem to no (a day recorded as a problem needs --replace-reason later)."
        if flagged
        else "Check that nothing was wrong before you confirm. Eric calling a day quiet is what the scorecard tests."
    )
    return f"{seen}\n{ask}\n{cmd}"


def missing_days(directory: Path, today: date) -> Dict[str, str]:
    """Days after the last recorded outcome, up to yesterday, with no outcome: day -> what to do next."""
    recorded = outcomes.latest_by_day(directory / "outcomes.jsonl")
    if not recorded:
        return {}
    day = date.fromisoformat(max(recorded)) + timedelta(days=1)
    out: Dict[str, str] = {}
    while day < today:
        key = day.isoformat()
        if key not in recorded:
            has_record = latest_record(directory / "days.jsonl", key) is not None
            out[key] = (
                f"python tools\\draft_outcome.py --day {key}"
                if has_record
                else "no shadow record: Eric's day was not saved"
            )
        day += timedelta(days=1)
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--day", default=date.today().isoformat())
    ap.add_argument("--dir", type=Path, default=ROOT / "sandbox" / "shadow")
    ap.add_argument("--missing", action="store_true", help="list the days still without an outcome")
    args = ap.parse_args(argv)
    if args.missing:
        gaps = missing_days(args.dir, date.today())
        if not gaps:
            print("No missing outcomes.")
        for key, what in gaps.items():
            print(f"{key}: {what}")
        return 0
    try:
        date.fromisoformat(args.day)
    except ValueError:
        print("day must look like 2026-11-24")
        return 2
    rec = latest_record(args.dir / "days.jsonl", args.day)
    existing = outcomes.latest_by_day(args.dir / "outcomes.jsonl").get(args.day)
    print(draft(rec, existing, args.day))
    return 0


if __name__ == "__main__":
    sys.exit(main())
