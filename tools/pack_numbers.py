"""Numbers for the decision pack, split honestly: the days the rules were tuned on, and the days after.

    python tools/pack_numbers.py                     # tuned up to 2026-11-13
    python tools/pack_numbers.py --tuned-to 2026-11-13

Reads sandbox/shadow/days.jsonl and outcomes.jsonl. Prints a Markdown table to paste into docs/decision-pack.md. Changes nothing.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.shadow_scorecard import load_records  # noqa: E402
from watch import outcomes, shadow  # noqa: E402


def split(
    records: Dict[str, Dict[str, Any]], recorded: Dict[str, Dict[str, Any]], tuned_to: str
) -> Dict[str, Dict[str, Any]]:
    parts = {
        "tuned on (scored on the days the rules were tuned with)": {d: r for d, r in records.items() if d <= tuned_to},
        "after tuning (the honest test)": {d: r for d, r in records.items() if d > tuned_to},
    }
    out: Dict[str, Dict[str, Any]] = {}
    for name, recs in parts.items():
        if not recs:
            out[name] = {
                "days": 0,
                "hits": 0,
                "false_alarms": 0,
                "misses": 0,
                "quiet": 0,
                "open": 0,
                "first": "-",
                "last": "-",
            }
            continue
        card = shadow.scorecard(recs, recorded, 0.0, 0.0)
        counts = card["counts"]
        out[name] = {
            "days": card["days"],
            "hits": card["hits"],
            "false_alarms": card["false_alarms"],
            "misses": card["misses"],
            "quiet": counts.get("quiet day", 0),
            "open": counts.get("no outcome yet", 0) + counts.get("incomplete", 0),
            "first": min(recs),
            "last": max(recs),
        }
    return out


def table(parts: Dict[str, Dict[str, Any]]) -> str:
    lines = [
        "| Window | Days | Hits | False alarms | Missed | Quiet | Not scored yet |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, p in parts.items():
        window = f"{name}, {p['first']} to {p['last']}" if p["days"] else f"{name}: none yet"
        lines.append(
            f"| {window} | {p['days']} | {p['hits']} | {p['false_alarms']} | {p['misses']} | {p['quiet']} | {p['open']} |"
        )
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", type=Path, default=ROOT / "sandbox" / "shadow")
    ap.add_argument("--tuned-to", default="2026-11-13")
    args = ap.parse_args(argv)
    records = load_records(args.dir / "days.jsonl")
    if not records:
        print("no shadow days yet")
        return 2
    print(table(split(records, outcomes.latest_by_day(args.dir / "outcomes.jsonl"), args.tuned_to)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
