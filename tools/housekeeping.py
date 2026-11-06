"""Retention for Eric's sandbox outputs: remove old run summaries and alerts, cap the log size.

    python tools/housekeeping.py                 # report only (dry run)
    python tools/housekeeping.py --apply         # delete files older than 30 days
    python tools/housekeeping.py --days 14 --apply

Touches only counts-only outputs: runs/cycle_*.json, runs/run_*.json, alerts/outbox/*.txt, alerts/delivered/*.txt, and
trims logs/eric.log. Never touches the inbox, the databases, latest.json or access_report.json. Works only on a folder named
"sandbox". For humans and the scheduler, never for the Eric agent.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

LOG_MAX_BYTES = 1_000_000
LOG_KEEP_BYTES = 200_000
PATTERNS = (
    ("runs", "cycle_*.json"),
    ("runs", "run_*.json"),
    ("alerts/outbox", "*.txt"),
    ("alerts/delivered", "*.txt"),
)


def old_files(sandbox: Path, days: float, now: Optional[float] = None) -> List[Path]:
    cutoff = (time.time() if now is None else now) - days * 86400
    found: List[Path] = []
    for sub, pattern in PATTERNS:
        folder = sandbox / sub
        if folder.is_dir():
            for p in folder.glob(pattern):
                if p.is_file() and not p.is_symlink() and p.stat().st_mtime < cutoff:
                    found.append(p)
    return sorted(found)


def trim_log(log: Path) -> bool:
    """Keep only the newest part of an oversized log. True if trimmed."""
    if not log.is_file() or log.stat().st_size <= LOG_MAX_BYTES:
        return False
    data = log.read_bytes()[-LOG_KEEP_BYTES:]
    data = data[data.find(b"\n") + 1 :]  # start on a whole line
    log.write_bytes(data)
    return True


def run(sandbox: Path, days: float, apply: bool) -> Dict[str, Any]:
    if sandbox.name != "sandbox":
        raise ValueError("housekeeping only runs on a folder named 'sandbox'")
    files = old_files(sandbox, days)
    removed = 0
    if apply:
        for p in files:
            p.unlink()
            removed += 1
    trimmed = trim_log(sandbox / "logs" / "eric.log") if apply else False
    return {"older_than_days": days, "found": len(files), "removed": removed, "log_trimmed": trimmed, "applied": apply}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sandbox", type=Path, default=Path("sandbox"))
    ap.add_argument("--days", type=float, default=30)
    ap.add_argument("--apply", action="store_true", help="delete (default is a dry run)")
    args = ap.parse_args(argv)
    try:
        result = run(args.sandbox, args.days, args.apply)
    except ValueError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    print(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
