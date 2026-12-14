"""Pipeline map gaps: check the map file and list the tables ERIC has seen that nobody has recorded anything about yet.

    python tools/map_gaps.py                       # this computer's ERIC folder (sandbox/pulse)
    python tools/map_gaps.py --feed <folder>       # the team feed copies
    python tools/map_gaps.py --map <file>          # check another map file

The map (watch/pipeline_map.json) is written by people, from the SOPs, and reviewed by people. ERIC never edits it and never guesses
a fact for it. This tool only says whether the file is valid and which table names still have nothing recorded (names only, no values).
Exit 0 = valid, 1 = the file is not valid, 2 = no check to read.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, List, Mapping, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import web  # noqa: E402
from watch import pipeline_map  # noqa: E402


def tables_seen(snap: Mapping[str, Any]) -> List[str]:
    etl = snap.get("etl") or {}
    names = {str(r.get("table", "")) for r in list(etl.get("loaded") or []) + list(etl.get("failed") or [])}
    return sorted(n for n in names if n)


def gaps(
    tables: Sequence[str],
    map_path: Path = pipeline_map.MAP_FILE,
    regimes_path: Path = pipeline_map.REGIMES_FILE,
) -> List[str]:
    return [t for t in tables if not pipeline_map.info(t, map_path, regimes_path)["recorded"]]


def main(argv: Optional[Sequence[str]] = None, root: Path = ROOT) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--feed", type=Path, help="read the team feed folder instead of this computer's sandbox")
    ap.add_argument("--map", type=Path, default=pipeline_map.MAP_FILE, help="the map file to check")
    args = ap.parse_args(argv)
    try:
        entries = pipeline_map.load_map(args.map)
    except (pipeline_map.MapError, ValueError, OSError) as exc:
        print(f"map NOT valid: {str(exc)[:160]}")
        return 1
    print(f"map valid: {len(entries)} table(s) recorded")
    ctx = web.load_context(root, args.feed)
    if ctx is None:
        print("no check to read, so no gaps listed")
        return 2
    seen = tables_seen(ctx.snap)
    missing = gaps(seen, args.map)
    print(f"tables seen in the latest check: {len(seen)}; with nothing recorded: {len(missing)}")
    for t in missing:
        print(f"  {t}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
