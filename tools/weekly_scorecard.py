"""Write the weekly scorecard, and mail it only when told to and only to the address given.

    python tools/weekly_scorecard.py                          # print it; nothing is mailed
    python tools/weekly_scorecard.py --to name@example.com    # also deliver it (mail mode and server come from the mail settings)

Reads ERIC's own files (sandbox/pulse/history.jsonl, would_have_done.jsonl, sandbox/shadow/outcomes.jsonl). The recipient is
always chosen on the command line, so the weekly mail goes to one person until the team sign-off. In mail mode "file" the message
is only written to sandbox/mail. Send on Fridays by a scheduled task that Amaan creates; nothing here schedules itself.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import draft_outcome  # noqa: E402
from watch import mailer, outcomes, weekly  # noqa: E402


def _lines(path: Path) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if path.exists():
        for raw in path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(raw))
            except ValueError:
                continue
    return out


def build(root: Path, today: date, feed: Optional[Path] = None) -> "tuple[str, str]":
    """Read ERIC's files from <root>/sandbox, or from the team feed folder when feed is given (history, would-have-done, outcomes)."""
    pulse_dir = feed if feed is not None else root / "sandbox" / "pulse"
    shadow_dir = feed if feed is not None else root / "sandbox" / "shadow"
    history = _lines(pulse_dir / "history.jsonl")
    wdd = _lines(pulse_dir / "would_have_done.jsonl")
    recorded = outcomes.latest_by_day(shadow_dir / "outcomes.jsonl")
    missing = draft_outcome.missing_days(shadow_dir, today)
    return weekly.build(history, today, recorded, list(missing), wdd)


def main(argv: Optional[Sequence[str]] = None, root: Path = ROOT) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--to", help="deliver to this one address (otherwise nothing is mailed)")
    ap.add_argument("--day", default=date.today().isoformat(), help="the last day of the week (default today)")
    ap.add_argument("--feed", type=Path, help="read the team feed folder instead of this computer's sandbox")
    args = ap.parse_args(argv)
    try:
        today = date.fromisoformat(args.day)
    except ValueError:
        print("day must look like 2026-12-18")
        return 2
    subject, body = build(root, today, args.feed)
    print(subject + "\n\n" + body)
    if not args.to:
        return 0
    if not mailer._ADDR_RE.match(args.to):
        print("not sent: --to is not an e-mail address")
        return 2
    try:
        base = mailer.load_settings()
    except (OSError, ValueError) as exc:
        print(f"not sent: mail settings not used ({type(exc).__name__})")
        return 2
    one = mailer.MailSettings(base.mode, (args.to,), base.send_on, base.smtp_config)
    print("mail: " + mailer.deliver(one, subject, body, root / "sandbox" / "mail", datetime.now()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
