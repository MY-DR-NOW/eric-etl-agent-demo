"""Level 3 dry run, day by day: what ERIC would have done, next to what the ETL's own step did. Read-only; counts, times and words only.

    python tools/l3_compare.py                      # reads sandbox/pulse/l3_dry_run.jsonl
    python tools/l3_compare.py --feed <folder>      # the feed copy, if it was published there
    python tools/l3_compare.py --days 14

For RESTORE_ACTIVE_LIST each day shows ERIC's first RESTORE decision, the time the ETL's restore step really restored (or gave up), and
the gap in minutes. ERIC checks every 15 minutes and the ETL's step every minute, so a gap up to 15 minutes is the checking rhythm, not a
disagreement. A day where ERIC wanted to restore more than 15 minutes BEFORE the ETL did is marked EARLY: ERIC would have acted too soon.
For DEFER_FOR_STORAGE each day shows whether ERIC would have deferred, and why. Nothing here changes anything.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from watch import l3  # noqa: E402

RHYTHM = 15


def _minutes(hhmm: str) -> Optional[int]:
    try:
        return int(hhmm[:2]) * 60 + int(hhmm[3:5])
    except ValueError:
        return None


def read_lines(path: Path) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not path.exists():
        return out
    for raw in path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def compare(lines: Sequence[Dict[str, Any]], days: int = 14) -> List[str]:
    by_day: Dict[str, List[Dict[str, Any]]] = {}
    for r in lines:
        by_day.setdefault(str(r.get("date")), []).append(r)
    out: List[str] = []
    for day in sorted(by_day)[-days:]:
        rows = by_day[day]
        restore = [r for r in rows if r.get("action") == l3.RESTORE]
        first = next((r for r in restore if r.get("decision") == "RESTORE"), None)
        etl = next((str(r.get("etl_restored")) for r in reversed(restore) if r.get("etl_restored")), "")
        gave = next((str(r.get("etl_gave_up")) for r in reversed(restore) if r.get("etl_gave_up")), "")
        if first is None and not etl and not gave:
            part = "restore: nothing to do" if restore else "restore: no night state read"
        else:
            mine = str(first.get("time")) if first else "never"
            theirs = etl or (f"gave up {gave}" if gave else "not yet")
            note = ""
            a, b = _minutes(mine), _minutes(etl)
            if a is not None and b is not None:
                note = f" ({a - b:+d} min)" + (" EARLY" if b - a > RHYTHM else "")
            part = f"restore: ERIC would at {mine}, ETL did at {theirs}{note}"
        defers = [r for r in rows if r.get("action") == l3.DEFER and r.get("decision") == "DEFER"]
        sp = f"defer: would defer ({defers[0].get('reason')})" if defers else "defer: no"
        out.append(f"{day}  {part};  {sp}")
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--feed", type=Path, help="read the feed folder instead of sandbox/pulse")
    ap.add_argument("--days", type=int, default=14)
    args = ap.parse_args(argv)
    folder = args.feed if args.feed is not None else args.root / "sandbox" / "pulse"
    lines = read_lines(folder / l3.LOG_NAME)
    if not lines:
        print("No Level 3 dry-run lines yet.")
        return 0
    print("Level 3 dry run: ERIC's decisions beside what the ETL did. Nothing was carried out.")
    for text in compare(lines, args.days):
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
