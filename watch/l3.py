"""Level 3 dry run: what ERIC WOULD do to run the day, written next to what the ETL's own tools actually did. Nothing is carried out.

Two actions, both decisions only (there is no executor, no process start, no file write outside ERIC's own folder):
  * RESTORE_ACTIVE_LIST: after the morning load, put the table map's active flags back. The ETL's `night_restore` step already does this
    on a one-minute poll; this is ERIC's copy of that step's rule, so a person can compare the two for two weeks before ERIC is allowed to
    be the one that decides. The rule (from the ETL's own code, read 12/14, its defaults): nothing to do unless the night control
    switched the list this morning; nothing more once it has restored or given up; give up at 19:30; wait while the morning load is not
    recorded and it is before 12:30; wait while a run holds the lock; otherwise restore.
  * DEFER_FOR_STORAGE: hold the next full run while the storage monitor's latest summary shows a database or disk at CRITICAL, or a
    database with 3 days or fewer to full.
Not covered yet, on purpose: starting the morning load when the gate is satisfied, and the night stop. Both depend on how the gate goes
live and on the morning list; they are decisions for Amaan and the ETL owner (`docs/eric-next-plan.md`, section 12).

Inputs are names, times, counts and fixed words only. The night state comes from the snapshot (`ERIC_NIGHT_DIR`, off unless set).
Lines go to `l3_dry_run.jsonl` in ERIC's own folder. `tools/l3_compare.py` pairs ERIC's decision with what the ETL did.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

RESTORE, DEFER = "RESTORE_ACTIVE_LIST", "DEFER_FOR_STORAGE"
LOG_NAME = "l3_dry_run.jsonl"
RESTORE_BY = 12 * 60 + 30  # the ETL's default restore_by (its config can change it)
GIVE_UP = 19 * 60 + 30  # the ETL's default give_up
DAYS_TO_FULL_LIMIT = 3


def restore_decision(now: datetime, night: Mapping[str, Any], loaded: bool, busy: bool) -> str:
    """NONE, WAIT, RESTORE or GIVE_UP: the ETL's `night_restore` rule, minus its retry timer (ERIC only decides, it does not retry)."""
    if not night or not night.get("switched"):
        return "NONE"
    if night.get("restored") or night.get("gave_up"):
        return "NONE"
    minutes = now.hour * 60 + now.minute
    if minutes >= GIVE_UP:
        return "GIVE_UP"
    if not loaded and minutes < RESTORE_BY:
        return "WAIT"
    return "WAIT" if busy else "RESTORE"


def storage_defer(storage: Optional[Mapping[str, Any]]) -> str:
    """The reason to defer, in names and fixed words, or "" for none."""
    if not storage:
        return ""
    for d in storage.get("databases") or []:
        if d.get("level") == "CRITICAL":
            return f"{d.get('name')}: CRITICAL"
        days = d.get("days_to_full")
        if isinstance(days, (int, float)) and days <= DAYS_TO_FULL_LIMIT:
            return f"{d.get('name')}: about {days} days to full"
    for k in storage.get("disks") or []:
        if k.get("level") == "CRITICAL":
            return f"disk {k.get('volume')}: CRITICAL"
    return ""


def plan(snap: Mapping[str, Any], now: datetime, storage: Optional[Mapping[str, Any]] = None) -> List[Dict[str, Any]]:
    """Pure: the decisions for this check. Never runs anything."""
    out: List[Dict[str, Any]] = []
    night = snap.get("night")
    if isinstance(night, dict) and night.get("readable"):
        gate, lock = snap.get("gate") or {}, snap.get("lock") or {}
        loaded = "MORNING_LOADED" in (gate.get("mailed_today") or [])
        busy = bool(lock.get("present")) or not lock.get("readable", True)  # a lock that can not be read counts as busy
        out.append(
            {
                "action": RESTORE,
                "decision": restore_decision(now, night, loaded, busy),
                "night_key": str(night.get("key") or ""),
                "loaded": loaded,
                "busy": busy,
                "etl_restored": str(night.get("restored") or ""),
                "etl_gave_up": str(night.get("gave_up") or ""),
            }
        )
    if storage:
        reason = storage_defer(storage)
        out.append({"action": DEFER, "decision": "DEFER" if reason else "NONE", "reason": reason})
    return out


def record(out_dir: Path, lines: List[Dict[str, Any]], now: datetime) -> int:
    """Append a line when a decision (or the ETL's own result) changed today. Returns how many lines were written."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / LOG_NAME
    today = f"{now:%Y-%m-%d}"
    last: Dict[str, str] = {}
    if path.exists():
        for raw in path.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(raw)
            except ValueError:
                continue
            if r.get("date") == today:
                last[str(r.get("action"))] = json.dumps(
                    [r.get("decision"), r.get("etl_restored"), r.get("etl_gave_up"), r.get("reason")]
                )
    written = 0
    with open(str(path), "a", encoding="utf-8") as fh:
        for ln in lines:
            sig = json.dumps([ln.get("decision"), ln.get("etl_restored"), ln.get("etl_gave_up"), ln.get("reason")])
            if last.get(str(ln["action"])) == sig:
                continue
            rec = dict(ln, at=now.isoformat(timespec="seconds"), date=today, time=f"{now:%H:%M}", mode="dry-run L3")
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
            written += 1
    return written
