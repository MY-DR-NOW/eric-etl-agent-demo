"""ETL Pulse runbook: for each alert, why it happened, what to check, what to do, who owns it, and which tracker ids match.

The runbook is data (watch/runbook.json), reviewed by people. Eric never edits it and never runs anything from it. Text is shown
as text. Pure functions, standard library only.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

RUNBOOK_FILE = Path(__file__).with_name("runbook.json")
TEXT_FIELDS = ("why", "check", "fix", "owner")
MAX_TEXT = 200
TRACKER = re.compile(r"^ETL-\d{3}$")
DATE_PART = re.compile(r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2})?")


@dataclass(frozen=True)
class Explanation:
    why: str
    check: str
    fix: str
    owner: str
    tracker: Tuple[str, ...]


def _check_entry(where: str, entry: Any) -> None:
    if not isinstance(entry, dict):
        raise ValueError(f"{where}: entry must be an object")
    for field in TEXT_FIELDS:
        if field in entry:
            text = entry[field]
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"{where}.{field}: must be non-empty text")
            if len(text) > MAX_TEXT:
                raise ValueError(f"{where}.{field}: longer than {MAX_TEXT} characters")
    for t in entry.get("tracker", []):
        if not isinstance(t, str) or not TRACKER.match(t):
            raise ValueError(f"{where}.tracker: not an ETL id")


def validate(data: Mapping[str, Any]) -> Dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("runbook must be an object")
    for section in ("alerts", "causes"):
        block = data.get(section)
        if not isinstance(block, dict):
            raise ValueError(f"runbook.{section} must be an object")
        for name, entry in block.items():
            _check_entry(f"{section}.{name}", entry)
    return dict(data)


def load_runbook(path: Optional[Path] = None) -> Dict[str, Any]:
    """Reads and checks the runbook. Raises ValueError (bad content) or OSError (missing file)."""
    text = Path(path or RUNBOOK_FILE).read_text(encoding="utf-8-sig")
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ValueError("runbook is not valid JSON") from exc
    return validate(data)


def alert_prefix(key: str) -> str:
    return key.split(":", 1)[0]


def explain(runbook: Mapping[str, Any], key: str, cause: Optional[str] = None) -> Explanation:
    """Plain words for one alert. A known cause word supplies the why and any tracker ids; the alert kind supplies the rest."""
    alert = (runbook.get("alerts") or {}).get(alert_prefix(key)) or {}
    cause_entry = (runbook.get("causes") or {}).get(cause or "") or {}
    why = cause_entry.get("why") or alert.get("why") or "No runbook entry for this alert yet. Read the detail above."
    tracker = tuple(dict.fromkeys(list(alert.get("tracker", [])) + list(cause_entry.get("tracker", []))))
    return Explanation(
        why=why,
        check=alert.get("check") or "Read the detail above and the ETL log on the VM.",
        fix=alert.get("fix") or "Ask the ETL on-call before acting.",
        owner=alert.get("owner") or "ETL on-call",
        tracker=tracker,
    )


def normal_key(key: str) -> str:
    """The key without its dates, so the same problem on different days compares equal."""
    return DATE_PART.sub("", key)


def seen_before(
    key: str, history: Iterable[Mapping[str, Any]], today: str, days: int = 14, limit: int = 3
) -> List[str]:
    """Earlier days (newest first, at most `limit`, within `days`) when the same problem was open."""
    now = date.fromisoformat(today)
    earliest = now - timedelta(days=days)
    want = normal_key(key)
    seen = set()
    for row in history:
        day = str(row.get("now", ""))[:10]
        try:
            d = date.fromisoformat(day)
        except ValueError:
            continue
        if not (earliest <= d < now):
            continue
        if any(normal_key(str(k)) == want for k in row.get("alerts") or []):
            seen.add(day)
    return sorted(seen, reverse=True)[:limit]


def open_days(key: str, history: Iterable[Mapping[str, Any]], today: str, max_days: int = 60) -> Tuple[int, str]:
    """How many days in a row this problem has been open, counting today (it is open now), and the first of those days."""
    want = normal_key(key)
    days_with: Set[str] = set()
    for row in history:
        if any(normal_key(str(k)) == want for k in row.get("alerts") or []):
            days_with.add(str(row.get("now", ""))[:10])
    day = date.fromisoformat(today)
    count, first = 1, today
    for _ in range(max_days):
        day -= timedelta(days=1)
        if day.isoformat() not in days_with:
            break
        count, first = count + 1, day.isoformat()
    return count, first


def explain_all(
    runbook: Mapping[str, Any], alerts: Sequence[Any], history: Sequence[Mapping[str, Any]], today: str
) -> Dict[str, Dict[str, Any]]:
    """Plain-words notes for each open alert, keyed by alert key. Used by the board and the mail."""
    out: Dict[str, Dict[str, Any]] = {}
    for a in alerts:
        e = explain(runbook, a.key, getattr(a, "cause", "") or None)
        out[a.key] = {
            "why": e.why,
            "check": e.check,
            "fix": e.fix,
            "owner": e.owner,
            "tracker": list(e.tracker),
            "seen": seen_before(a.key, history, today),
        }
        n, since = open_days(a.key, history, today)
        out[a.key]["open_days"] = n
        out[a.key]["since"] = since
    return out
