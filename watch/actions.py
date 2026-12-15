"""Demo-mode actions: what ERIC WOULD do about a problem, with the checks it ran. Nothing here carries anything out.

Two actions, both proposals only:
  * OPEN_TRACKER_ROW: a drafted row for each CRITICAL alert, written to ERIC's own queue file. A person accepts it into the tracker.
  * RELOAD_TABLE: reload one failed table, only when ERIC is certain. Certain means every pre-condition passes:
      1. the cause is REQUEST_LIMIT (a fixed word from the collector);
      2. the file audit shows the file complete (stable, ready);
      3. no other load is running (lock free and no ETL log line in the last 10 minutes);
      4. at most one reload per table per day;
      5. the table has not already been reloaded since the failure (the ETL's own retry may have done it);
      6. all retries are used: the ETL keeps an attempt count per file, retries it itself, and permanently skips it once the
         count reaches MAX_RETRIES (3). ERIC resets a file only at that limit, never while the ETL still has a retry to make.
         Without the read-only login ERIC cannot see the count, so this check is "unknown" and ERIC is never certain.
    A check that cannot be made from the data at hand is "unknown", and unknown is not certain. After a real reload the row count
    must be inside the table's usual band; otherwise stop and alert (written in the proposal, not run here).

Rules that do not change:
  * There is no executor in this module (no database, process or file-moving code at all). `carry_out()` calls the kill switch
    guard first, then refuses. A real write lives in `watch/writes.py`, behind its own gates: the writes switch, a written approval
    line per action and environment, enough named approvers in `watch/approval_queue.py`, and a fresh re-check of the pre-conditions.
  * Only names, times, counts and fixed words are used. Text found in a log or alert is data, never an instruction.
  * Output goes to ERIC's own folder: `would_have_done.jsonl` (the long-lead evidence for Level 3) and `tracker_queue.csv`.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set

from watch import killswitch

RELOAD, TRACKER = "RELOAD_TABLE", "OPEN_TRACKER_ROW"
PASS, FAIL, UNKNOWN = "pass", "fail", "unknown"
QUIET_MINUTES = 10
LOG_NAME, QUEUE_NAME = "would_have_done.jsonl", "tracker_queue.csv"
QUEUE_COLUMNS = ["date", "time", "key", "process", "level", "tables", "cause", "tracker_hint", "title", "status"]
MAX_RETRIES = 3  # the ETL's own limit per file (MAX_RETRIES in its config); a file at the limit is skipped for good
POST_CHECK = "After a real reload the row count must be inside the table's usual band; otherwise stop and alert."


class ActionsNotEnabled(Exception):
    """Real actions are not switched on."""


@dataclass
class Check:
    name: str
    status: str
    detail: str = ""


@dataclass
class Proposal:
    key: str
    action: str
    table: str
    title: str
    checks: List[Check] = field(default_factory=list)
    certain: bool = False
    status: str = ""
    row: Dict[str, str] = field(default_factory=dict)  # a drafted tracker row, for OPEN_TRACKER_ROW


TABLE_KEYED = ("LOAD_FAILED", "COLUMNS")  # alert keys of the form PREFIX:<table>:<date>; other keys hold dates or times


def table_of_key(key: str) -> str:
    parts = key.split(":")
    return parts[1] if parts[0] in TABLE_KEYED and len(parts) > 2 else ""


def _reload_checks(
    snap: Mapping[str, Any],
    alert: Any,
    table: str,
    now: datetime,
    audit_ready: Optional[Set[str]],
    reloaded_today: Set[str],
    attempts: Optional[Mapping[str, int]] = None,
) -> List[Check]:
    etl = snap.get("etl") or {}
    lock = snap.get("lock") or {}
    checks = [
        Check(
            "cause is REQUEST_LIMIT", PASS if alert.cause == "REQUEST_LIMIT" else FAIL, alert.cause or "no cause word"
        )
    ]
    if audit_ready is None:
        checks.append(Check("file complete in the audit", UNKNOWN, "no per-table audit stage in the snapshot"))
    else:
        checks.append(Check("file complete in the audit", PASS if table in audit_ready else FAIL))
    last = str(etl.get("last_line") or "")
    try:
        recent = bool(last) and (now - datetime.fromisoformat(last.replace(" ", "T"))) < timedelta(
            minutes=QUIET_MINUTES
        )
    except ValueError:
        recent = True  # cannot read the time: assume busy
    if lock.get("present") or recent:
        checks.append(Check("no other load running", FAIL, "lock present or ETL log line in the last 10 minutes"))
    elif not lock.get("readable", True) or not etl.get("readable", True):
        checks.append(Check("no other load running", UNKNOWN, "lock or log not readable"))
    else:
        checks.append(Check("no other load running", PASS))
    checks.append(Check("at most one reload per table per day", FAIL if table in reloaded_today else PASS))
    failed_ts = ""
    for f in etl.get("failed") or []:
        if f.get("table") == table:
            failed_ts = str(f.get("ts") or "")
    reloaded = any(
        r.get("table") == table and failed_ts and str(r.get("ts") or "") > failed_ts for r in etl.get("loaded") or []
    )
    checks.append(Check("not already reloaded since the failure", FAIL if reloaded else PASS))
    if attempts is None or table not in attempts:
        checks.append(Check("all retries used", UNKNOWN, "the ETL's attempt count needs the read-only login"))
    else:
        used = int(attempts[table])
        checks.append(Check("all retries used", PASS if used >= MAX_RETRIES else FAIL, f"{used} of {MAX_RETRIES} used"))
    return checks


def plan(
    snap: Mapping[str, Any],
    alerts: Sequence[Any],
    now: datetime,
    notes: Optional[Mapping[str, Mapping[str, Any]]] = None,
    audit_ready: Optional[Set[str]] = None,
    reloaded_today: Optional[Set[str]] = None,
    attempts: Optional[Mapping[str, int]] = None,
) -> List[Proposal]:
    """Pure: the proposals for these alerts. Never runs anything."""
    out: List[Proposal] = []
    done = reloaded_today or set()
    for a in alerts:
        prefix = a.key.split(":")[0]
        table = table_of_key(a.key)
        if prefix == "LOAD_FAILED" and table:
            checks = _reload_checks(snap, a, table, now, audit_ready, done, attempts)
            certain = all(c.status == PASS for c in checks)
            blockers = [c.name for c in checks if c.status != PASS]
            out.append(
                Proposal(
                    a.key,
                    RELOAD,
                    table,
                    f"Reload {table}",
                    checks,
                    certain,
                    "would reload (demo)" if certain else "would propose and wait: " + "; ".join(blockers),
                )
            )
        if a.level == "CRITICAL":
            tracker = ", ".join(str(t) for t in ((notes or {}).get(a.key) or {}).get("tracker") or [])
            row = {
                "date": f"{now:%Y-%m-%d}",
                "time": f"{now:%H:%M}",
                "key": a.key,
                "process": a.process,
                "level": a.level,
                "tables": table,
                "cause": a.cause,
                "tracker_hint": tracker,
                "title": a.title,
                "status": "draft",
            }
            out.append(
                Proposal(
                    a.key, TRACKER, table, f"Draft a tracker row: {a.title}", [], True, "drafted for a person", row
                )
            )
    return out


def _safe_cell(value: str) -> str:
    text = str(value).replace("\r", " ").replace("\n", " ")
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text  # a spreadsheet must not read a cell as a formula


def reloaded_today_from_log(out_dir: Path, today: str) -> Set[str]:
    """Tables a real reload was recorded for today. Always empty while there is no executor."""
    path = out_dir / LOG_NAME
    seen: Set[str] = set()
    if not path.exists():
        return seen
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get("action") == "RELOAD_EXECUTED" and rec.get("date") == today:
            seen.add(str(rec.get("table")))
    return seen


def record(out_dir: Path, proposals: Sequence[Proposal], now: datetime) -> int:
    """Append new would-have-done lines and queue new tracker drafts. Returns how many lines were written."""
    out_dir.mkdir(parents=True, exist_ok=True)
    log, queue = out_dir / LOG_NAME, out_dir / QUEUE_NAME
    today = f"{now:%Y-%m-%d}"
    seen: Set[str] = set()
    if log.exists():
        for line in log.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            seen.add(f"{r.get('date')}|{r.get('key')}|{r.get('action')}|{r.get('certain')}")
    written = 0
    with open(str(log), "a", encoding="utf-8") as fh:
        for p in proposals:
            ident = f"{today}|{p.key}|{p.action}|{p.certain}"
            if ident in seen:
                continue
            seen.add(ident)
            fh.write(
                json.dumps(
                    {
                        "at": now.isoformat(timespec="seconds"),
                        "date": today,
                        "key": p.key,
                        "action": p.action,
                        "table": p.table,
                        "certain": p.certain,
                        "status": p.status,
                        "checks": [{"name": c.name, "status": c.status} for c in p.checks],
                        "mode": "demo",
                    },
                    sort_keys=True,
                )
                + "\n"
            )
            written += 1
            if p.action == TRACKER:
                fresh = not queue.exists()
                with open(str(queue), "a", encoding="utf-8", newline="") as qf:
                    w = csv.writer(qf)
                    if fresh:
                        w.writerow(QUEUE_COLUMNS)
                    w.writerow([_safe_cell(p.row.get(c, "")) for c in QUEUE_COLUMNS])
    return written


def accept_draft(root: Path, key: str, label: str, now: datetime, env: Optional[Mapping[str, str]] = None) -> bool:
    """Mark the drafted tracker row for this alert key as accepted by an approver. Returns True if a draft row was changed.

    Kill switch first (raises `KillSwitchOn`). This only edits ERIC's own queue file. A person still enters the row in the tracker:
    the standard library can not write xlsx.
    """
    killswitch.guard(root, env)
    queue = root / "sandbox" / "pulse" / QUEUE_NAME
    if not queue.exists():
        return False
    with open(str(queue), encoding="utf-8", newline="") as fh:
        rows = list(csv.reader(fh))
    if not rows or "key" not in rows[0] or "status" not in rows[0]:
        return False
    k, s = rows[0].index("key"), rows[0].index("status")
    changed = False
    for r in rows[1:]:
        if len(r) > max(k, s) and r[k] == key and r[s] == "draft":
            r[s] = f"accepted by {label} {now:%Y-%m-%d}"
            changed = True
    if changed:
        tmp = queue.with_name(queue.name + ".tmp")
        with open(str(tmp), "w", encoding="utf-8", newline="") as fh:
            csv.writer(fh).writerows(rows)
        tmp.replace(queue)
    return changed


def carry_out(root: Path, proposal: Proposal, env: Optional[Mapping[str, str]] = None) -> None:
    """Kill switch first; then refuse. Demo proposals are never carried out from here (see `watch/writes.py` for real writes)."""
    killswitch.guard(root, env)
    raise ActionsNotEnabled(f"{proposal.action} is not enabled: real actions need a written approval per action")
