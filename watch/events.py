"""Read the file audit's event log (a read-only copy) and keep only named, shape-checked fields.

Each line of the log is one JSON object. Only the fields in KEPT_FIELDS are used. The free-text fields (`detail`,
`source_ref`) and anything else are dropped without being read into an Event, because free text is where a sign-in
name, a server name or a patient value could hide. A line is refused, and counted by reason, if a kept text field does
not match a strict pattern (letters, digits, underscore, dot, dash only) or a number is not a plain non-negative integer.
Refusals are counted, never printed with their content.

Times in the log are UTC. `Event.ts` is the same moment in MST (UTC-7, no daylight saving), the time zone people use.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

MST_OFFSET = timedelta(hours=-7)
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"

KEPT_FIELDS = (
    "event_utc",
    "table_name",
    "file_name",
    "stage",
    "status",
    "size_bytes",
    "row_count",
    "col_count",
    "duration_sec",
    "event_key",
)

_TABLE_RE = re.compile(r"^[A-Za-z0-9_]{1,128}$")
_FILE_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,200}$")
_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,23}$")
_KEY_RE = re.compile(r"^[0-9a-f]{64}$")
_FIELD_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,40}$")


@dataclass(frozen=True)
class Event:
    ts_utc: datetime
    ts: datetime  # MST
    table: str
    file_name: str
    stage: str
    status: str
    size_bytes: Optional[int]
    row_count: Optional[int]
    col_count: Optional[int]
    duration_sec: Optional[int]
    event_key: str


@dataclass
class ReadResult:
    events: List[Event]
    lines: int
    refused: Dict[str, int]
    dropped_fields: List[str]  # names only


class _Refuse(Exception):
    pass


def _number(value: Any, name: str) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _Refuse("bad_" + name)
    return int(value)


def _text(value: Any, pattern: "re.Pattern[str]", name: str) -> str:
    if not isinstance(value, str) or not pattern.match(value):
        raise _Refuse("bad_" + name)
    return int(value)


def parse_event(obj: Any) -> Event:
    """Turn one decoded line into an Event, or raise _Refuse(reason)."""
    if not isinstance(obj, dict):
        raise _Refuse("not_an_object")
    missing = [f for f in KEPT_FIELDS if f not in obj]
    if missing:
        raise _Refuse("missing_field")
    raw_time = obj["event_utc"]
    try:
        ts_utc = datetime.strptime(raw_time, TIME_FORMAT) if isinstance(raw_time, str) else None
    except ValueError:
        ts_utc = None
    if ts_utc is None:
        raise _Refuse("bad_event_utc")
    return Event(
        ts_utc=ts_utc,
        ts=ts_utc + MST_OFFSET,
        table=_text(obj["table_name"], _TABLE_RE, "table_name"),
        file_name=_text(obj["file_name"], _FILE_RE, "file_name"),
        stage=_text(obj["stage"], _CODE_RE, "stage"),
        status=_text(obj["status"], _CODE_RE, "status"),
        size_bytes=_number(obj["size_bytes"], "size_bytes"),
        row_count=_number(obj["row_count"], "row_count"),
        col_count=_number(obj["col_count"], "col_count"),
        duration_sec=_number(obj["duration_sec"], "duration_sec"),
        event_key=_text(obj["event_key"], _KEY_RE, "event_key"),
    )


def read_events(path: Path) -> ReadResult:
    """Read every line; return the clean events and counts of what was refused or dropped. Never raises on bad lines."""
    events: List[Event] = []
    refused: Dict[str, int] = {}
    dropped: Dict[str, bool] = {}
    lines = 0
    with open(str(path), encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            if not raw.strip():
                continue
            lines += 1
            try:
                obj = json.loads(raw)
            except ValueError:
                refused["not_json"] = refused.get("not_json", 0) + 1
                continue
            if isinstance(obj, dict):
                for key in obj:
                    if key not in KEPT_FIELDS:
                        dropped[key if isinstance(key, str) and _FIELD_NAME_RE.match(key) else "<odd name>"] = True
            try:
                events.append(parse_event(obj))
            except _Refuse as exc:
                refused[str(exc)] = refused.get(str(exc), 0) + 1
    return ReadResult(events=events, lines=lines, refused=refused, dropped_fields=sorted(dropped))
