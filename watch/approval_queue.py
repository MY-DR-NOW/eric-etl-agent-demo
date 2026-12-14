"""The approval queue: what ERIC proposes, who approved it, and how it ended. ERIC's own file, append-only.

One line per event in `sandbox/approvals/queue.jsonl`: proposed, approved, rejected, executed, failed. The state of a proposal is
worked out by reading the lines in order, so two people clicking at once can not overwrite each other.

Rules that do not change:
  * An approval belongs to ONE proposal, named by a hash of its content (action, environment, table, alert key, day). A different
    proposal has a different hash and needs its own approvals.
  * An approval is valid for 4 hours from the moment the proposal was (re)made, and a changed proposal (for example its checks
    turned from pass to fail) starts again with no approvals.
  * The same label can not approve twice. DEV and STG need 1 approver, PROD needs 2 different ones, anything else (the demo) needs 1.
  * Only approvers named by `watch/identity.py` can approve. Labels are stored, never sign-in names.
  * A proposal whose checks are not all "pass" can be looked at but not approved.
  * Free text is never stored: names of tables and alert keys, fixed words, labels and times only.
  * Writing here changes nothing in any system. Carrying out is `watch/writes.py`, behind its own gates.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

DIR_PARTS = ("sandbox", "approvals")
QUEUE_NAME = "queue.jsonl"
EXPIRY = timedelta(hours=4)
NEEDED = {"DEV": 1, "STG": 1, "PROD": 2}
DEMO = "DEMO"
ENVS = ("DEV", "STG", "PROD", DEMO)
NAME_OK = re.compile(r"^[A-Za-z0-9_.:\-]{1,200}$")
# 12/14 decision (Amaan): do not log these two in the tracker yet. They never become a tracker proposal here.
HELD_FOR_TRACKER = ("LOCK_STALE", "BAD_ROWS")

PENDING, APPROVED, REJECTED, EXPIRED, EXECUTED, FAILED = (
    "pending",
    "approved",
    "rejected",
    "expired",
    "executed",
    "failed",
)


@dataclass
class Entry:
    id: str
    action: str
    env: str
    table: str
    key: str
    day: str
    title: str
    certain: bool
    blockers: List[str]
    needed: int
    proposed_at: str
    expires: str
    approvals: List[str] = field(default_factory=list)
    rejected_by: str = ""
    result: str = ""  # "", executed or failed (the last result line)
    result_note: str = ""
    status: str = PENDING


def queue_path(root: Path) -> Path:
    return root.joinpath(*DIR_PARTS) / QUEUE_NAME


def proposal_id(action: str, env: str, table: str, key: str, day: str) -> str:
    text = json.dumps([action, env, table, key, day], sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def needed_for(env: str) -> int:
    return NEEDED.get(env, 1)


def _read(root: Path) -> List[Dict[str, Any]]:
    path = queue_path(root)
    if not path.exists():
        return []
    out: List[Dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def _append(root: Path, rec: Mapping[str, Any]) -> None:
    path = queue_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, sort_keys=True) + "\n")


def _status(e: Entry, now: datetime) -> str:
    if e.result in (EXECUTED, FAILED):
        return e.result
    if e.rejected_by:
        return REJECTED
    if now > datetime.fromisoformat(e.expires):
        return EXPIRED
    return APPROVED if len(e.approvals) >= e.needed else PENDING


def entries(root: Path, now: datetime) -> List[Entry]:
    """Every proposal with its current state, newest last. A later 'proposed' line for the same id starts it again."""
    by_id: Dict[str, Entry] = {}
    order: List[str] = []
    for rec in _read(root):
        ev, pid = rec.get("ev"), str(rec.get("id") or "")
        if ev == "proposed":
            try:
                at = datetime.fromisoformat(str(rec["at"]))
                by_id[pid] = Entry(
                    pid,
                    str(rec["action"]),
                    str(rec["env"]),
                    str(rec["table"]),
                    str(rec["key"]),
                    str(rec["day"]),
                    str(rec["title"]),
                    bool(rec["certain"]),
                    [str(b) for b in rec.get("blockers") or []],
                    int(rec["needed"]),
                    at.isoformat(timespec="seconds"),
                    (at + EXPIRY).isoformat(timespec="seconds"),
                )
            except (KeyError, ValueError, TypeError):
                continue
            if pid in order:
                order.remove(pid)
            order.append(pid)
        elif pid in by_id:
            e = by_id[pid]
            label = str(rec.get("label") or "")
            if ev == "approved" and label and label not in e.approvals:
                e.approvals.append(label)
            elif ev == "rejected" and label:
                e.rejected_by = label
            elif ev in (EXECUTED, FAILED):
                e.result, e.result_note = ev, str(rec.get("note") or "")
    out = [by_id[p] for p in order]
    for e in out:
        e.status = _status(e, now)
    return out


def get(root: Path, pid: str, now: datetime) -> Optional[Entry]:
    for e in entries(root, now):
        if e.id == pid:
            return e
    return None


def propose(
    root: Path,
    action: str,
    env: str,
    table: str,
    key: str,
    title: str,
    certain: bool,
    blockers: Sequence[str],
    now: datetime,
) -> Optional[str]:
    """Queue a proposal. Returns its id, or None if it was not queued (bad name, held, or unchanged since the last run)."""
    if env not in ENVS or not all(NAME_OK.match(x) for x in (action, table or "x", key)):
        return None
    if action == "OPEN_TRACKER_ROW" and key.split(":")[0] in HELD_FOR_TRACKER:
        return None
    day = f"{now:%Y-%m-%d}"
    pid = proposal_id(action, env, table, key, day)
    live = get(root, pid, now)
    if live is not None and live.status in (EXECUTED, FAILED, REJECTED):
        return None  # finished or refused for today: do not ask again
    if (
        live is not None
        and live.status in (PENDING, APPROVED)
        and live.certain == certain
        and live.blockers == list(blockers)
    ):
        return None  # nothing changed since the last run
    _append(
        root,
        {
            "ev": "proposed",
            "id": pid,
            "at": now.isoformat(timespec="seconds"),
            "action": action,
            "env": env,
            "table": table,
            "key": key,
            "day": day,
            "title": title[:120],
            "certain": certain,
            "blockers": [str(b)[:80] for b in blockers][:10],
            "needed": needed_for(env) if action == "REGISTRY_RESET" else 1,  # a tracker row needs one approver anywhere
        },
    )
    return pid


def approve(root: Path, pid: str, label: str, now: datetime) -> Tuple[bool, str]:
    """Record one approval. Returns (recorded, a short plain reason)."""
    e = get(root, pid, now)
    if not label:
        return False, "you are not on the approvers list"
    if e is None:
        return False, "no such proposal"
    if e.status != PENDING:
        return False, f"this proposal is {e.status}"
    if not e.certain:
        return False, "the checks do not all pass, so it can not be approved"
    if label in e.approvals:
        return False, "you have already approved this"
    _append(root, {"ev": "approved", "id": pid, "label": label, "at": now.isoformat(timespec="seconds")})
    return True, "approval recorded"


def reject(root: Path, pid: str, label: str, now: datetime) -> Tuple[bool, str]:
    e = get(root, pid, now)
    if not label:
        return False, "you are not on the approvers list"
    if e is None:
        return False, "no such proposal"
    if e.status not in (PENDING, APPROVED):
        return False, f"this proposal is {e.status}"
    _append(root, {"ev": "rejected", "id": pid, "label": label, "at": now.isoformat(timespec="seconds")})
    return True, "rejection recorded"


def finish(root: Path, pid: str, ok: bool, note: str, now: datetime) -> None:
    """Record how it ended. `note` is a fixed word or short plain phrase made by ERIC, never text read from outside."""
    _append(
        root,
        {"ev": EXECUTED if ok else FAILED, "id": pid, "note": note[:120], "at": now.isoformat(timespec="seconds")},
    )


def sync(root: Path, proposals: Sequence[Any], env: str, now: datetime) -> int:
    """Queue what the Pulse proposed (`watch.actions.Proposal` objects). Returns how many lines were added."""
    added = 0
    for p in proposals:
        blockers = [] if p.certain else [c.name for c in p.checks if c.status != "pass"] or ["not certain"]
        if p.action == "RELOAD_TABLE":
            action = "REGISTRY_RESET"
        elif p.action == "OPEN_TRACKER_ROW":
            action = "OPEN_TRACKER_ROW"
        else:
            continue
        if propose(root, action, env, p.table, p.key, p.title, p.certain, blockers, now):
            added += 1
    return added
