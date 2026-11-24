"""Record what really happened on a morning. This is the ground truth Eric's shadow results are scored against.

    python tools/record_outcome.py --day 2026-11-12 --problem no --touches 0
    python tools/record_outcome.py --day 2026-11-13 --problem yes --first-notice 07:20 --first-load 08:03 --touches 2 --note "late files, loaded by hand"

--problem yes   something really was wrong that morning (late, empty, missing, failed)
--first-notice  when a person or the audit first noticed it (24-hour, MST)
--first-load    when the real load actually started (24-hour, MST)
--touches       how many times a person had to step in
--replace-reason  needed to change a day recorded as a problem into no problem (plain words)
Entries are appended; a later entry for the same day replaces the earlier one in the scorecard and the earlier stays in the file.
No file names, sign-ins or server names: the note is plain words only.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from watch import outcomes  # noqa: E402


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--day", required=True)
    ap.add_argument("--problem", choices=["yes", "no"], required=True)
    ap.add_argument("--first-notice")
    ap.add_argument("--first-load")
    ap.add_argument("--touches", type=int, default=0)
    ap.add_argument("--note", default="")
    ap.add_argument("--replace-reason", default="")
    ap.add_argument("--file", type=Path, default=ROOT / "sandbox" / "shadow" / "outcomes.jsonl")
    args = ap.parse_args(argv)
    refusal = outcomes.downgrade_refusal(args.file, args.day, args.problem == "yes", args.replace_reason)
    if refusal:
        print("not saved: " + refusal)
        return 2
    note = (
        "CORRECTION: " + args.replace_reason + ("; " + args.note if args.note else "")
        if args.replace_reason.strip()
        else args.note
    )
    try:
        entry = outcomes.make_entry(
            args.day,
            args.problem == "yes",
            args.first_notice,
            args.first_load,
            args.touches,
            note,
            datetime.utcnow(),
        )
    except outcomes.OutcomeError as exc:
        print("not saved: " + str(exc))
        return 2
    outcomes.append_entry(args.file, entry)
    print(f"saved outcome for {args.day}: problem={args.problem}, touches={args.touches}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
