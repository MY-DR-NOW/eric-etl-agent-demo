"""Deliver Eric's outbox alerts.

    python tools/deliver_alerts.py --spool PATH     # copy alerts to a folder (local stand-in for email / Teams)
    python tools/deliver_alerts.py                  # real sender: refuses until a credential is wired in (exit 1)
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from etl.delivery import NotConfigured, Sender, SpoolSender, deliver_outbox  # noqa: E402


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sandbox", type=Path, default=Path("sandbox"))
    ap.add_argument("--spool", type=Path, default=None)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    sender: Sender
    if args.spool:
        sender = SpoolSender(args.spool)
    else:
        sender = NotConfigured()
    result = deliver_outbox(args.sandbox, sender)
    print(json.dumps({k: len(v) for k, v in result.items()}))
    return 1 if (result["failed"] or result["blocked"]) else 0


if __name__ == "__main__":
    sys.exit(main())
