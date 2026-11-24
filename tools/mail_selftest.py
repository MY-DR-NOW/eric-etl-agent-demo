"""Send one clearly labelled test message through Eric's own mailer and keep a record of the result. Run it ON THE VM.

    python tools/mail_selftest.py

Uses the settings in use now (ERIC_MAIL_SETTINGS or watch/eric_mail.json): the same recipients and the same SMTP block as a real alert.
In file mode nothing is sent and the result says so, so it never counts as proof. The record (sandbox/mail/selftest.jsonl) holds the
time, the mode and the plain status text, never a password, server or address. The dead-man check reads it: in send mode it raises a
PROBLEM if no test has succeeded in the last 7 days. Exit code 0 only when a message really went out.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from watch import mailer  # noqa: E402

RECORD = ("sandbox", "mail", "selftest.jsonl")


def run(root: Path, now: datetime, settings: mailer.MailSettings, transport: mailer.Transport) -> bool:
    subject = f"Eric mail test {now:%Y-%m-%d %H:%M}"
    body = (
        "This is a test message from Eric. No action is needed.\n"
        "It proves that Eric can send mail from this machine to this list.\n"
    )
    result = mailer.deliver(settings, subject, body, root.joinpath(*RECORD[:2]), now, transport)
    ok = result.startswith("sent to")
    entry = {"ts": now.strftime("%Y-%m-%d %H:%M:%S"), "mode": settings.mode, "ok": ok, "result": result}
    path = root.joinpath(*RECORD)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")
    print(result)
    return ok


def last_success(root: Path) -> Optional[datetime]:
    """Time of the newest successful test, or None."""
    path = root.joinpath(*RECORD)
    best: Optional[datetime] = None
    if not path.exists():
        return None
    for raw in path.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(raw)
            if e.get("ok") is True:
                t = datetime.strptime(str(e["ts"]), "%Y-%m-%d %H:%M:%S")
                best = t if best is None or t > best else best
        except (ValueError, KeyError, TypeError):
            continue
    return best


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        settings = mailer.load_settings()
    except ValueError as exc:
        print(f"mail settings refused: {exc}")
        return 2
    if settings.mode != "send":
        print(
            "mail mode is 'file': nothing will be sent. Set mode to 'send' in the mail settings, then run this again."
        )
    return 0 if run(ROOT, datetime.now(), settings, mailer.smtp_transport) else 1


if __name__ == "__main__":
    sys.exit(main())
