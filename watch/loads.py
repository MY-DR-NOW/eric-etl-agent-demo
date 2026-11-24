"""What the ETL loaded: read the safe load list (from tools/extract_load_log.py) and add load findings to a verdict.

Strict reader: a line must have exactly ts, table, file_day and status, each in its expected shape, or it is refused. Read-only and
deterministic. A table counts as loaded for a day when a file stamped with that day was loaded at or before the check time; a
failure that was later loaded is not a failure.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from datetime import date, datetime, time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

from watch.checker import ANOMALY, FAIL, PASS, WAIT, Finding, Verdict, _names, first_arrivals
from watch.events import Event

FIELDS = {"ts", "table", "file_day", "status"}
OPTIONAL = {"reason"}  # only a fixed word from REASONS, never text from the log
REASONS = {"REQUEST_LIMIT"}  # SQL request limit (error 10928/10929): temporary, a later reload usually works
_TABLE_RE = re.compile(r"^[A-Za-z0-9_]{1,128}$")
STATUSES = {"LOADED", "FAILED"}


@dataclass(frozen=True)
class Load:
    ts: datetime  # MST, from the ETL log
    table: str
    file_day: date
    status: str
    reason: str = ""


def read_loads(path: Path) -> Tuple[List[Load], int, Dict[str, int]]:
    """(loads, lines read, refused counts by reason). Never raises on a bad line."""
    loads: List[Load] = []
    refused: Dict[str, int] = {}
    lines = 0

    def refuse(why: str) -> None:
        refused[why] = refused.get(why, 0) + 1

    with open(str(path), encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            if not raw.strip():
                continue
            lines += 1
            try:
                obj = json.loads(raw)
            except ValueError:
                refuse("not_json")
                continue
            if not isinstance(obj, dict) or not FIELDS <= set(obj) or set(obj) - FIELDS - OPTIONAL:
                refuse("bad_fields")
                continue
            try:
                ts = datetime.strptime(str(obj["ts"]), "%Y-%m-%d %H:%M:%S")
                fday = date.fromisoformat(str(obj["file_day"]))
            except ValueError:
                refuse("bad_time")
                continue
            table, status = obj["table"], obj["status"]
            if not isinstance(table, str) or not _TABLE_RE.match(table):
                refuse("bad_table")
                continue
            if status not in STATUSES:
                refuse("bad_status")
                continue
            reason = obj.get("reason", "")
            if reason != "" and reason not in REASONS:
                refuse("bad_reason")
                continue
            loads.append(Load(ts, table, fday, status, reason))
    return loads, lines, refused


def load_findings(
    loads: Sequence[Load], day: date, as_of: time, arrived: Set[str], covered: Optional[datetime]
) -> List[Finding]:
    """LOAD_FAILED (FAIL) for today's files that failed and were not loaded later; LOADED_SO_FAR (INFO) for the count.

    If the load list does not reach the check time, only LOAD_LOG_BEHIND (INFO) is returned: nothing is guessed.
    """
    upto = datetime.combine(day, as_of)
    if covered is None or covered < upto:
        reach = f"{covered:%Y-%m-%d %H:%M}" if covered else "nothing"
        return [
            Finding(
                "LOAD_LOG_BEHIND", "INFO", f"the load list reaches {reach}, so loads are not judged at {as_of:%H:%M}"
            )
        ]
    loaded: Set[str] = set()
    failed: Set[str] = set()
    limited: Set[str] = set()
    for ld in loads:
        if ld.file_day != day or ld.ts > upto:
            continue
        (loaded if ld.status == "LOADED" else failed).add(ld.table)
        if ld.status == "FAILED" and ld.reason == "REQUEST_LIMIT":
            limited.add(ld.table)
    out: List[Finding] = []
    still = sorted(failed - loaded)
    if still:
        out.append(
            Finding(
                "LOAD_FAILED",
                "FAIL",
                f"{len(still)} file(s) failed to load and were not loaded since: {_names(still)}",
                tuple(still),
            )
        )
    cause = sorted(set(still) & limited)
    if cause:
        out.append(
            Finding(
                "LOAD_REQUEST_LIMIT",
                "INFO",
                f"{len(cause)} of them stopped on the SQL request limit (error 10928): it is temporary, "
                "so a reload outside the busy window should work",
                tuple(cause),
            )
        )
    done = len(arrived & loaded)
    out.append(
        Finding(
            "LOADED_SO_FAR",
            "INFO",
            f"{done} of {len(arrived)} file(s) that arrived today (usual or not) were loaded by {as_of:%H:%M}",
        )
    )
    return out


_RANK = {PASS: 0, WAIT: 1, ANOMALY: 2, FAIL: 3}


def with_loads(v: Verdict, extra: Sequence[Finding]) -> Verdict:
    """The verdict with load findings added; a FAIL finding makes it FAIL, nothing makes it milder."""
    verdict = v.verdict
    if any(f.level == "FAIL" for f in extra):
        verdict = FAIL
    elif any(f.level == "WARN" for f in extra) and _RANK[verdict] < _RANK[ANOMALY]:
        verdict = ANOMALY
    return replace(v, verdict=verdict, findings=list(v.findings) + list(extra))


def load_covered(loads: Sequence[Load], seen: Optional[datetime]) -> Optional[datetime]:
    last = max((ld.ts for ld in loads), default=None)
    if last is None:
        return seen
    return max(last, seen) if seen is not None else last


def add_to(v: Verdict, todays: Sequence[Event], loads: Sequence[Load], covered: Optional[datetime]) -> Verdict:
    """Add load findings to a Checker verdict, using the tables that had arrived by the check time."""
    upto = datetime.combine(v.day, v.as_of)
    arrived = set(first_arrivals(todays, upto))
    return with_loads(v, load_findings(loads, v.day, v.as_of, arrived, covered))
