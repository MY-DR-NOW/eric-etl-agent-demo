"""Holidays: Eric treats a listed holiday like a weekend (watch/calendar.json). Standard library only; reads the file once."""

from __future__ import annotations

import json
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import FrozenSet, Optional

CALENDAR_FILE = Path(__file__).with_name("calendar.json")


def _parse(data: dict) -> FrozenSet[date]:  # type: ignore[type-arg]
    out = set()
    for entry in data.get("holidays", []):
        if not isinstance(entry, dict) or not isinstance(entry.get("date"), str):
            raise ValueError("calendar.json: each holiday needs a date")
        out.add(date.fromisoformat(entry["date"]))
    return frozenset(out)


@lru_cache(maxsize=4)
def _load(path: str) -> FrozenSet[date]:
    p = Path(path)
    if not p.exists():
        return frozenset()
    return _parse(json.loads(p.read_text(encoding="utf-8-sig")))


def holidays(path: Optional[Path] = None) -> FrozenSet[date]:
    return _load(str(path or CALENDAR_FILE))


def is_weekend_like(day: date, path: Optional[Path] = None) -> bool:
    """Saturday, Sunday or a listed holiday."""
    return day.weekday() >= 5 or day in holidays(path)
