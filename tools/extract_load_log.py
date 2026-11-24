"""Run ON THE VM: turn the ETL's own log into a small, safe load list for Eric. Standard library only; reads, never changes the log.

    python extract_load_log.py --source C:\\ETL_PROJECT\\logs\\etl_log.csv --out "<share>\\audit_feed\\loads_latest.jsonl"

The ETL log can hold SQL and parameter values, so nothing of a message is copied. Only two kinds of line are used:
  "<time>, <level>, END, Completed <file>"  -> LOADED
  "<time>, <level>, FAILED, ... <file> ..." -> FAILED
and from each only the time, the table name, the date stamped in the file name and LOADED or FAILED are written. Every other line is
skipped. Output is one JSON object per line: {"ts": "YYYY-MM-DD HH:MM:SS", "table": "MDN__X", "file_day": "YYYY-MM-DD",
"status": "LOADED"}. A failed line caused by the SQL request limit (error 10928/10929) also gets "reason": "REQUEST_LIMIT" (a fixed
word, never log text). It also writes <out stem>.copied_at.txt with the time of this run, so Eric knows how far the list reaches.
Only the last --days days (default 21) are kept. The output is written to a temporary file and then moved into place.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}), ([A-Z_]+), ([A-Z_]+), (.*)$")
STAMP = r"__(\d{4})_(\d{2})_(\d{2})_\d{2}_\d{2}_\d{2}(?:_part\d+)?\.txt"
LIMIT = re.compile(
    r"\b1092[89]\b|request limit", re.IGNORECASE
)  # SQL request limit; only this word is kept, never the text
NAME = re.compile(r"(MDN(?:_FULL)?__[A-Za-z0-9_]+?)" + STAMP)
COMPLETED = re.compile(r"^Completed (MDN(?:_FULL)?__[A-Za-z0-9_]+?" + STAMP + ")")


def extract(lines: Iterable[str], since: str) -> List[Dict[str, str]]:
    """Safe records from log lines dated on or after `since` (YYYY-MM-DD). Message text is never kept."""
    out: List[Dict[str, str]] = []
    for raw in lines:
        m = LINE.match(raw.rstrip("\r\n"))
        if not m or m.group(1)[:10] < since:
            continue
        ts, status, msg = m.group(1), m.group(3), m.group(4)
        if status == "END":
            c = COMPLETED.match(msg)
            f = NAME.match(c.group(1)) if c else None
            kind = "LOADED"
        elif status == "FAILED":
            f = NAME.search(msg)
            kind = "FAILED"
        else:
            continue
        if f is None:
            continue
        rec = {"ts": ts, "table": f.group(1), "file_day": f"{f.group(2)}-{f.group(3)}-{f.group(4)}", "status": kind}
        if kind == "FAILED" and LIMIT.search(msg):
            rec["reason"] = "REQUEST_LIMIT"
        out.append(rec)
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--days", type=int, default=21)
    args = ap.parse_args(argv)
    if not args.source.is_file():
        print("source log not found")
        return 2
    now = datetime.now()
    since = (now - timedelta(days=args.days)).strftime("%Y-%m-%d")
    with open(str(args.source), encoding="utf-8", errors="replace") as fh:
        records = extract(fh, since)
    tmp = args.out.with_name(args.out.name + ".tmp")
    with open(str(tmp), "w", encoding="utf-8", newline="\n") as fh:
        for r in records:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(str(tmp), str(args.out))
    args.out.with_name(args.out.stem + ".copied_at.txt").write_text(now.strftime("%Y-%m-%dT%H:%M:%S"), encoding="utf-8")
    loaded = sum(1 for r in records if r["status"] == "LOADED")
    print(f"wrote {len(records)} load records since {since} ({loaded} loaded, {len(records) - loaded} failed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
