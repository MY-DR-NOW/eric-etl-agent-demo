"""ETL Pulse early warning: the usual time of the morning's first download and first table load, from recent days.

Pure functions. No files, no network, no clock: the snapshot carries "now" and the history rows carry "marks".
Only the first download and the first table load are measured today. The time the whole morning set finished is not in the
snapshot yet (the morning gate's state keeps no times), so no ETA for the full set is given.
A day type (weekday or weekend) is compared only with the same type. Fewer than MIN_DAYS similar days means no estimate.
"""

from __future__ import annotations

import math
import statistics
from datetime import date
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple

MIN_DAYS = 5
STAGES = ("sftp_first", "load_first")


def _hm_to_min(hm: str) -> int:
    h, m = hm.split(":")
    return int(h) * 60 + int(m)


def min_to_hm(minutes: int) -> str:
    return "%02d:%02d" % divmod(int(minutes), 60)


def marks(snap: Mapping[str, Any]) -> Dict[str, Optional[str]]:
    """The first download and first table load of today, as HH:MM (None when not yet)."""
    today = str(snap.get("now", ""))[:10]
    sftp_times = [
        str(r.get("mtime", ""))[11:16]
        for r in (snap.get("sftp") or {}).get("runs_today") or []
        if str(r.get("mtime", ""))[:10] == today and str(r.get("mtime", ""))[11:16]
    ]
    load_times = [
        str(x.get("ts", ""))[11:16]
        for x in (snap.get("etl") or {}).get("loaded") or []
        if isinstance(x, dict) and str(x.get("ts", ""))[:10] == today and str(x.get("ts", ""))[11:16]
    ]
    return {
        "sftp_first": min(sftp_times) if sftp_times else None,
        "load_first": min(load_times) if load_times else None,
    }


def _similar_days(history: Iterable[Mapping[str, Any]], key: str, today: date) -> Dict[str, int]:
    """Earliest mark per earlier day, for days of the same type (weekend or weekday) as today."""
    weekend = today.weekday() >= 5
    seen: Dict[str, int] = {}
    for row in history:
        day_text = str(row.get("now", ""))[:10]
        try:
            d = date.fromisoformat(day_text)
        except ValueError:
            continue
        if d >= today or (d.weekday() >= 5) != weekend:
            continue
        value = (row.get("marks") or {}).get(key)
        if not value or len(str(value)) != 5:
            continue
        minutes = _hm_to_min(str(value))
        seen[day_text] = min(minutes, seen.get(day_text, minutes))
    return seen


def usual(history: Iterable[Mapping[str, Any]], today: date, key: str) -> Optional[Tuple[int, int]]:
    """(median, late) in minutes after midnight, or None when there are too few similar days.
    late is the 90th percentile (nearest rank)."""
    values = sorted(_similar_days(history, key, today).values())
    if len(values) < MIN_DAYS:
        return None
    median = int(statistics.median(values))
    late = values[max(math.ceil(0.9 * len(values)) - 1, 0)]
    return median, late


def eta_line(history: Iterable[Mapping[str, Any]], today: date, snap_marks: Mapping[str, Optional[str]]) -> str:
    """One plain line for the board: the first load today against its usual time."""
    u = usual(history, today, "load_first")
    actual = snap_marks.get("load_first")
    if u is None:
        return "No usual time yet: fewer than %d similar days of history." % MIN_DAYS
    median, late = u
    usual_text = f"usual first table load {min_to_hm(median)}, late after {min_to_hm(late)}"
    if actual:
        return f"First table load today {actual}; {usual_text}."
    return f"No table load yet today; {usual_text}."
