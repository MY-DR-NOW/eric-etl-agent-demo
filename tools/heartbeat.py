"""Heartbeat: an independent check, run from another computer, that ERIC's published board is still fresh.

    python tools/heartbeat.py --board "<the published Control Room file>"      # default limit: 30 minutes
    python tools/heartbeat.py --board "<file>" --limit 30 --dry-run             # show the verdict, mail nothing

Why: the dead-man check runs on the same VM as the Pulse, so if the VM or its task scheduler stops, nothing alerts. This runs
elsewhere and only looks at the age of one published file. It mails once per stale spell and once when the board is fresh again,
using the same mail settings and the DEADMAN trigger as the dead-man check (mode "file" writes the message and sends nothing).
It reads no ETL file and no content of the board, only the file's age. The output never prints the path, only the file name.
Exit 0 = fresh, 1 = stale or missing, 2 = could not run.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from watch import mailer  # noqa: E402

LIMIT_MINUTES = 30


def check(board: Path, now: datetime, limit: int = LIMIT_MINUTES) -> Tuple[str, str]:
    """('OK' | 'STALE', one plain sentence). A missing board is stale."""
    try:
        age = (now - datetime.fromtimestamp(board.stat().st_mtime)).total_seconds() / 60.0
    except OSError:
        return "STALE", f"{board.name} cannot be read or does not exist"
    if age > limit:
        return "STALE", f"{board.name} was last written {int(age)} minutes ago (limit {limit})"
    return "OK", f"{board.name} was written {max(int(age), 0)} minutes ago"


def run(
    board: Path,
    root: Path,
    settings: Optional[mailer.MailSettings],
    transport: mailer.Transport,
    now: datetime,
    limit: int = LIMIT_MINUTES,
    dry_run: bool = False,
) -> int:
    status, detail = check(board, now, limit)
    out = root / "sandbox" / "heartbeat"
    out.mkdir(parents=True, exist_ok=True)
    state_file = out / "state.json"
    state: Dict[str, Any] = {}
    if state_file.exists():
        try:
            state = json.loads(state_file.read_text(encoding="utf-8"))
        except ValueError:
            state = {}
    mailed_stale = bool(state.get("mailed_stale"))
    result = "nothing to send"
    send = settings is not None and "DEADMAN" in settings.send_on and not dry_run
    if status == "STALE" and not mailed_stale and send and settings is not None:
        result = mailer.deliver(
            settings,
            "ERIC heartbeat: the published board is stale",
            f"{detail}.\n\nThe VM or its Pulse task may have stopped. Check the VM and the ERIC tasks.\n"
            "This check runs on another computer than the VM, so it still works when the VM does not.\n",
            out / "mail",
            now,
            transport,
        )
        if not result.startswith("not sent"):
            state["mailed_stale"] = True
    elif status == "OK" and mailed_stale and send and settings is not None:
        result = mailer.deliver(
            settings,
            "ERIC heartbeat: the published board is fresh again",
            f"{detail}.\n",
            out / "mail",
            now,
            transport,
        )
        if not result.startswith("not sent"):
            state["mailed_stale"] = False
    state["last"] = {"at": now.isoformat(timespec="seconds"), "status": status}
    state_file.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
    print(f"heartbeat {now:%H:%M}: {status}; {detail}; mail: {result}")
    return 0 if status == "OK" else 1


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--board", help="the published Control Room file (or set ERIC_HEARTBEAT_BOARD)")
    ap.add_argument("--limit", type=int, default=LIMIT_MINUTES, help="minutes before the board counts as stale")
    ap.add_argument("--dry-run", action="store_true", help="show the verdict and mail nothing")
    args = ap.parse_args(argv)
    board_text = args.board or os.environ.get("ERIC_HEARTBEAT_BOARD", "")
    if not board_text or args.limit < 5:
        print("need --board (or ERIC_HEARTBEAT_BOARD) and a limit of at least 5 minutes")
        return 2
    try:
        settings: Optional[mailer.MailSettings] = mailer.load_settings()
    except (OSError, ValueError) as exc:
        print(f"mail settings not used: {type(exc).__name__}")
        settings = None
    return run(Path(board_text), ROOT, settings, mailer.smtp_transport, datetime.now(), args.limit, args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
