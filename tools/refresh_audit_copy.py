"""Take a dated, read-only copy of the file audit's event log for Eric to read. Never overwrites a copy.

    python tools/refresh_audit_copy.py --source "<path to events.jsonl>"

The source is only opened for reading. The copy goes to sandbox/audit_copy/events_YYYYMMDD_HHMMSS.jsonl. Before saving, the
copy is read with the same reader Eric uses: if any line is refused (not the expected shape, or a text field that could hold a
sign-in or server name), nothing is saved. Prints counts only.

If the source has a stamp file beside it (events_latest.copied_at.txt, one line: the time the log was copied on the VM,
for example 2026-11-12T10:05:03), that time is recorded with the copy. Eric then knows the log was quiet until that time
instead of stopping at the last event. A stamp in the future, before the last event or unreadable is ignored and said so. Exit code 0 = saved or unchanged, 2 = refused or not found.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from watch.events import read_events  # noqa: E402
from watch.loads import read_loads  # noqa: E402
from watch.shadow import latest_copy, observed_until, sha256_file, write_observed  # noqa: E402


STAMP_SKEW_MINUTES = 10


def stamp_path(source: Path) -> Path:
    return source.with_name(source.stem + ".copied_at.txt")


def read_stamp(source: Path, last_event: datetime, now: datetime) -> Optional[datetime]:
    p = stamp_path(source)
    if not p.is_file():
        return None
    try:
        when = datetime.fromisoformat(p.read_text(encoding="utf-8-sig").strip()[:19])
    except ValueError:
        print("copy stamp unreadable; ignored")
        return None
    if when > now + timedelta(minutes=STAMP_SKEW_MINUTES) or when < last_event:
        print(f"copy stamp {when:%Y-%m-%d %H:%M} is in the future or before the last event; ignored")
        return None
    return when


def _check(staged: Path, kind: str) -> Tuple[int, int, Dict[str, int], List[str], Optional[datetime]]:
    """(lines, kept, refused, ignored field names, last time) for an event log or a load list."""
    if kind == "loads":
        loads, lines, refused = read_loads(staged)
        return lines, len(loads), refused, [], max((x.ts for x in loads), default=None)
    read = read_events(staged)
    return (
        read.lines,
        len(read.events),
        read.refused,
        list(read.dropped_fields),
        max((e.ts for e in read.events), default=None),
    )


def refresh(source: Path, dest: Path, now: datetime, kind: str = "events", stamp_now: bool = False) -> int:
    if not source.is_file():
        print("source file not found")
        return 2
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        staged = Path(tmp) / "events.jsonl"
        shutil.copyfile(str(source), str(staged))
        lines, kept, refused, ignored, last_or_none = _check(staged, kind)
        if not kept or refused or last_or_none is None:
            print(f"refused: {kept} line(s) kept, refused {refused or 0}; nothing saved")
            return 2
        last = last_or_none
        seen = now if stamp_now else read_stamp(source, last, now)
        sha = sha256_file(staged)
        newest = latest_copy(dest, kind)
        if newest is not None and sha256_file(newest) == sha:
            before = observed_until(newest)
            if seen is not None and (before is None or seen > before):
                write_observed(newest, seen)
                print(f"unchanged since {newest.name}; log seen quiet until {seen:%Y-%m-%d %H:%M} MST")
            else:
                print(f"unchanged since {newest.name}; no new copy")
            return 0
        target = dest / f"{kind}_{now:%Y%m%d_%H%M%S}.jsonl"
        if target.exists():
            print("a copy with this time stamp already exists; nothing saved")
            return 2
        shutil.copyfile(str(staged), str(target))
        if seen is not None:
            write_observed(target, seen)
    quiet = f"; log seen quiet until {seen:%H:%M}" if seen is not None else "; no copy stamp"
    print(
        f"saved {target.name}: {lines} lines, last event {last:%Y-%m-%d %H:%M} MST{quiet}; fields ignored: {', '.join(ignored) or 'none'}"
    )
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--kind", choices=["events", "loads"], default="events")
    ap.add_argument(
        "--stamp-now",
        action="store_true",
        help="the source is the live log itself (on the VM), so it was seen up to now; no stamp file needed",
    )
    ap.add_argument("--dest", type=Path)
    args = ap.parse_args(argv)
    dest = args.dest or ROOT / "sandbox" / ("audit_copy" if args.kind == "events" else "load_copy")
    return refresh(args.source, dest, datetime.now(), args.kind, args.stamp_now)


if __name__ == "__main__":
    sys.exit(main())
