"""Take a dated, read-only copy of the file audit's event log for Eric to read. Never overwrites a copy.

    python tools/refresh_audit_copy.py --source "<path to events.jsonl>"

The source is only opened for reading. The copy goes to sandbox/audit_copy/events_YYYYMMDD_HHMMSS.jsonl. Before saving, the
copy is read with the same reader Eric uses: if any line is refused (not the expected shape, or a text field that could hold a
sign-in or server name), nothing is saved. Prints counts only. Exit code 0 = saved or unchanged, 2 = refused or not found.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from watch.events import read_events  # noqa: E402
from watch.shadow import latest_copy, sha256_file  # noqa: E402


def refresh(source: Path, dest: Path, now: datetime) -> int:
    if not source.is_file():
        print("source file not found")
        return 2
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        staged = Path(tmp) / "events.jsonl"
        shutil.copyfile(str(source), str(staged))
        read = read_events(staged)
        if not read.events or read.refused:
            print(f"refused: {len(read.events)} line(s) kept, refused {read.refused or 0}; nothing saved")
            return 2
        sha = sha256_file(staged)
        newest = latest_copy(dest)
        if newest is not None and sha256_file(newest) == sha:
            print(f"unchanged since {newest.name}; no new copy")
            return 0
        target = dest / f"events_{now:%Y%m%d_%H%M%S}.jsonl"
        if target.exists():
            print("a copy with this time stamp already exists; nothing saved")
            return 2
        shutil.copyfile(str(staged), str(target))
    last = max(e.ts for e in read.events)
    print(
        f"saved {target.name}: {read.lines} lines, last event {last:%Y-%m-%d %H:%M} MST; fields ignored: {', '.join(read.dropped_fields)}"
    )
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--dest", type=Path, default=ROOT / "sandbox" / "audit_copy")
    args = ap.parse_args(argv)
    return refresh(args.source, args.dest, datetime.now())


if __name__ == "__main__":
    sys.exit(main())
