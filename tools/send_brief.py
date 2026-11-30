"""Send (or, in file mode, only write) today's brief when it needs a person, at most once per day and check time.

    python tools/send_brief.py --at 12:00               # today
    python tools/send_brief.py --day 2026-11-16 --at 08:00

Reads sandbox/brief/brief_<day>_<HHMM>.txt and sandbox/deadman/status_<day>.txt. A message goes out when the brief's verdict is in
send_on, or the dead-man check has a PROBLEM and DEADMAN is in send_on (watch/eric_mail.json). A marker in sandbox/mail/ stops a
second message for the same day and time. Mode "file" (the default) writes the message to sandbox/mail/ and sends nothing.
The message is short: the verdict, one line per problem, the 'What to do' line and the dead-man PROBLEM lines. The full brief stays in sandbox/brief.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, time
from pathlib import Path
from typing import List, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from watch import mailer, pages  # noqa: E402


def verdict_of(brief: str) -> Optional[str]:
    lines = brief.splitlines()
    second = lines[1] if len(lines) > 1 else ""
    for code, (word, _) in pages.VERDICT_WORDS.items():
        if second.startswith(word + ":"):
            return code
    return None


PROBLEM_LINE_MAX = 160


def short_body(brief: str, status: str) -> str:
    """The short alert: the verdict, one line per problem, the 'What to do' line and the dead-man PROBLEM lines."""
    keep: List[str]
    if not brief:
        keep = ["No brief was written for this time. Eric's daily run may not have happened."]
    else:
        lines = brief.splitlines()
        keep = lines[:2]
        in_problems = False
        for line in lines[2:]:
            text = line.strip()
            if not text:
                in_problems = False
            elif text == "Problems:":
                in_problems = True
            elif text.startswith("What to do:"):
                keep.append(text)
            elif in_problems and line.startswith("- "):
                keep.append(text[:PROBLEM_LINE_MAX] + ("..." if len(text) > PROBLEM_LINE_MAX else ""))
    keep += ["Dead-man: " + line.strip() for line in status.splitlines() if "PROBLEM" in line]
    return "\n".join(keep) + "\n"


def run(
    root: Path, day: date, at: time, now: datetime, settings: mailer.MailSettings, transport: mailer.Transport
) -> str:
    brief_file = root / "sandbox" / "brief" / f"brief_{day.isoformat()}_{at:%H%M}.txt"
    status_file = root / "sandbox" / "deadman" / f"status_{day.isoformat()}.txt"
    outbox = root / "sandbox" / "mail"
    marker = outbox / f"done_{day.isoformat()}_{at:%H%M}.txt"
    if marker.exists():
        return "already handled for this day and time"
    brief = brief_file.read_text(encoding="utf-8") if brief_file.exists() else ""
    status = status_file.read_text(encoding="utf-8") if status_file.exists() else ""
    verdict = verdict_of(brief) if brief else None
    deadman_problem = "PROBLEM" in status or not brief
    if not mailer.should_send(settings, verdict, deadman_problem):
        return f"nothing to send (verdict {verdict or 'none'}, dead-man {'problem' if deadman_problem else 'ok'})"
    word = pages.VERDICT_WORDS[verdict][0] if verdict else "No brief"
    subject = f"Eric: {word} - {day:%a} {day.day} {day:%b} {at:%H:%M}" + (
        " - dead-man problem" if deadman_problem else ""
    )
    body = short_body(brief, status)
    result = mailer.deliver(settings, subject, body, outbox, now, transport)
    marker.write_text(result + "\n", encoding="utf-8")
    return result


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--day")
    ap.add_argument("--at", default="12:00")
    args = ap.parse_args(argv)
    now = datetime.now()
    day = date.fromisoformat(args.day) if args.day else now.date()
    h, m = args.at.split(":")
    try:
        settings = mailer.load_settings()
    except ValueError as exc:
        print(f"mail settings refused: {exc}")
        return 2
    print(run(ROOT, day, time(int(h), int(m)), now, settings, mailer.smtp_transport))
    return 0


if __name__ == "__main__":
    sys.exit(main())
