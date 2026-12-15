"""The write path: after named approvals, carry out ONE fixed action. Every gate is closed until a person opens it.

Allow-list: one write action exists, REGISTRY_RESET. It asks the ETL to retry one failed file by doing what the ETL's own alert
mail tells a person to do: set that file's registry row back to PENDING with a zero attempt count. ERIC never loads anything; the ETL
picks the file up on its own next run. There is no free-form SQL anywhere in this module and no way to pass one in: the statements
below are fixed text, values go in as parameters, and the file name comes from the registry, not from a page or a log.

All of these must hold before anything is written (any one closed = nothing is done, and the reason is shown):
  1. the kill switch is off (checked first, again by `actions.carry_out`);
  2. `ERIC_WRITES=on`, set on the machine by a person;
  3. a written approval line for this action and environment is saved in `docs/write-approvals.txt`, for example
     `APPROVED DEV REGISTRY_RESET 2026-12-29 Amaan` (only a person creates that file; it does not exist in the repo);
  4. the environment is DEV or PROD (`ERIC_TARGET_ENV`; the demo environment is never written to) and its connection text is set in
     `ERIC_WRITE_CONN_<ENV>` on the machine (never in a file in the repo);
  5. no write failed earlier today (one failure stops all writes for the day);
  6. the proposal is approved by enough different approvers (DEV 1, PROD 2), within 4 hours, and its content still matches its hash;
  7. at the moment of the write the registry holds exactly ONE failed file for the table with all retries used (attempt count at the
     limit, so the ETL is skipping it), and every pre-condition
     in `watch/actions.py` passes again on fresh data (`recheck`). Any "unknown" or "fail" stops it.
The update must change exactly one row, or the transaction is rolled back. An intent line is written before the connection is opened and
a result line after, in ERIC's own `sandbox/approvals/writes.jsonl`: action, environment, table, file name, approver labels, times and
row counts. No server names, sign-in names or error text (only the error's type).
"""

from __future__ import annotations

import importlib
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Set, Tuple

from watch import actions, approval_queue, killswitch
from watch import pulse as rules

ROOT = Path(__file__).resolve().parent.parent
MAX_COPY_AGE_MINUTES = 6  # a share copy of the check is accepted only this fresh (needs a Pulse every 5 minutes)
APPROVAL_FILE = ROOT / "docs" / "write-approvals.txt"
LOG_NAME = "writes.jsonl"
ACTION = "REGISTRY_RESET"
WRITE_ENVS = ("DEV", "PROD")  # STG has no ETL_FILE_REGISTRY (checked 12/15), so there is no STG statement to run
SQL_READ = "SELECT file_name, attempt_count FROM dbo.ETL_FILE_REGISTRY WHERE status = 'FAILED' AND LOWER(table_name) = LOWER(?)"
SQL_RESET = (
    "UPDATE dbo.ETL_FILE_REGISTRY SET status = 'PENDING', attempt_count = 0, error_message = NULL "
    "WHERE LOWER(file_name) = LOWER(?) AND status = 'FAILED'"
)  # the ETL's own manual retry, plus a status guard
FILE_OK = re.compile(r"^[A-Za-z0-9_.\-]{1,200}$")
_APPROVED_LINE = re.compile(r"^APPROVED\s+(DEV|PROD)\s+([A-Z_]+)(?:\s|$)")
ROLLBACK = (
    "If the ETL has not run since: set the same file's row back to status FAILED with the attempt count in the result line. "
    "ERIC loads nothing, so there is no data to undo."
)

Recheck = Callable[[approval_queue.Entry, Mapping[str, int]], List[actions.Check]]
Connect = Callable[[str, Mapping[str, str]], Any]


@dataclass
class Result:
    status: str  # done, closed, refused or failed
    detail: str

    @property
    def ok(self) -> bool:
        return self.status == "done"


def log_path(root: Path) -> Path:
    return root.joinpath(*approval_queue.DIR_PARTS) / LOG_NAME


def _log(root: Path, rec: Mapping[str, Any]) -> None:
    path = log_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, sort_keys=True) + "\n")


def _records(root: Path) -> List[Dict[str, Any]]:
    path = log_path(root)
    out: List[Dict[str, Any]] = []
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def executed_tables(root: Path, today: str) -> Set[str]:
    """Tables a reset was carried out for today (feeds the pre-condition 'at most one reload per table per day')."""
    return {
        str(r.get("table"))
        for r in _records(root)
        if r.get("phase") == "result" and r.get("status") == "done" and str(r.get("at", ""))[:10] == today
    }


def failed_today(root: Path, today: str) -> bool:
    return any(
        r.get("phase") == "result" and r.get("status") == "failed" and str(r.get("at", ""))[:10] == today
        for r in _records(root)
    )


def written_approvals(path: Path = APPROVAL_FILE) -> Set[Tuple[str, str]]:
    """(environment, action) pairs with a written approval line. A missing file means none."""
    out: Set[Tuple[str, str]] = set()
    try:
        with open(str(path), encoding="utf-8-sig") as fh:
            for line in fh:
                m = _APPROVED_LINE.match(line.strip())
                if m:
                    out.add((m.group(1), m.group(2)))
    except OSError:
        pass
    return out


def target_env(environ: Optional[Mapping[str, str]] = None) -> str:
    """The environment this install writes to, from `ERIC_TARGET_ENV`. Anything else (or unset) is the demo, which never writes."""
    e = os.environ if environ is None else environ
    v = e.get("ERIC_TARGET_ENV", "").strip().upper()
    return v if v in approval_queue.ENVS else approval_queue.DEMO


def closed_gates(
    root: Path,
    env_name: str,
    now: datetime,
    environ: Optional[Mapping[str, str]] = None,
    approval_path: Path = APPROVAL_FILE,
) -> List[str]:
    """Plain names of every gate that is closed. Empty = all open. Does not touch anything."""
    e = os.environ if environ is None else environ
    out: List[str] = []
    if killswitch.is_stopped(root, e):
        out.append("kill switch is on")
    if e.get("ERIC_WRITES", "").strip().lower() != "on":
        out.append("writes are switched off")
    if env_name not in WRITE_ENVS:
        out.append("the environment is not DEV or PROD")
    else:
        if (env_name, ACTION) not in written_approvals(approval_path):
            out.append("no written approval for this action and environment")
        if not e.get("ERIC_WRITE_CONN_" + env_name, "").strip():
            out.append("no connection is set for the environment")
    if failed_today(root, f"{now:%Y-%m-%d}"):
        out.append("a write failed earlier today")
    return out


def recheck_from_snapshot(
    snap: Mapping[str, Any],
    now: datetime,
    audit_ready: Optional[Set[str]] = None,
    executed: Optional[Set[str]] = None,
    overrides: Optional[Dict[str, Any]] = None,
    max_age_minutes: Optional[int] = None,
) -> Recheck:
    """A `recheck` made from a FRESH snapshot: the alert must still be open and all six reload pre-conditions must pass again.

    The attempt count is the one just read from the registry, so the last check is a real number, not "unknown". With
    `max_age_minutes` (used when the snapshot is a copy from the share, not taken just now) the copy must also be that recent.
    """

    def run(entry: approval_queue.Entry, attempts: Mapping[str, int]) -> List[actions.Check]:
        if max_age_minutes is not None:
            try:
                age = (now - datetime.fromisoformat(str(snap["now"]))).total_seconds() / 60
            except (KeyError, ValueError):
                age = float("inf")
            if not -1 <= age <= max_age_minutes:
                return [actions.Check("the check is recent", actions.FAIL, f"older than {max_age_minutes} minutes")]
        open_now = [a for a in rules.judge(dict(snap), [], overrides or {}) if a.key == entry.key]
        if not open_now:
            return [actions.Check("the alert is still open", actions.FAIL, "not in the fresh check")]
        props = actions.plan(
            snap, open_now, now, audit_ready=audit_ready, reloaded_today=executed or set(), attempts=attempts
        )
        reloads = [p for p in props if p.action == actions.RELOAD]
        return reloads[0].checks if reloads else [actions.Check("a reload is proposed", actions.FAIL)]

    return run


def default_connect(env_name: str, environ: Mapping[str, str]) -> Any:
    """Open the write connection. The connection text lives in the machine's settings and is never logged or put in an error."""
    text = environ.get("ERIC_WRITE_CONN_" + env_name, "").strip()
    pyodbc = importlib.import_module("pyodbc")  # imported only when a write is really attempted
    return pyodbc.connect(text, timeout=15, autocommit=False)


def execute(
    root: Path,
    pid: str,
    now: datetime,
    recheck: Optional[Recheck] = None,
    environ: Optional[Mapping[str, str]] = None,
    connect: Connect = default_connect,
    approval_path: Path = APPROVAL_FILE,
) -> Result:
    """Carry out an approved proposal if every gate is open. Raises `KillSwitchOn` first thing if the switch is on."""
    e = os.environ if environ is None else environ
    killswitch.guard(root, e)
    entry = approval_queue.get(root, pid, now)
    if entry is None:
        return Result("refused", "no such proposal")
    if entry.action != ACTION:
        return Result("refused", "this action is not a write")
    if approval_queue.proposal_id(entry.action, entry.env, entry.table, entry.key, entry.day) != entry.id:
        return Result("refused", "the proposal no longer matches its hash")
    if entry.status != approval_queue.APPROVED:
        return Result("refused", f"the proposal is {entry.status}")
    if len(set(entry.approvals)) < entry.needed:
        return Result("refused", "not enough different approvers")
    env_name = target_env(e)
    if entry.env != env_name:
        return Result("refused", "the proposal was made for another environment")
    closed = closed_gates(root, env_name, now, e, approval_path)
    if closed:
        return Result("closed", "; ".join(closed))
    if recheck is None:
        return Result("refused", "no fresh check is available")
    base = {
        "id": pid,
        "action": ACTION,
        "env": env_name,
        "table": entry.table,
        "approvers": sorted(set(entry.approvals)),
    }
    _log(root, dict(base, phase="intent", at=now.isoformat(timespec="seconds")))
    conn: Any = None
    try:
        conn = connect(env_name, e)
        cur = conn.cursor()
        cur.execute(SQL_READ, (entry.table,))
        rows = cur.fetchall()
        if len(rows) != 1:
            conn.rollback()
            return _end(root, entry, base, now, "refused", f"{len(rows)} failed files for the table, need exactly 1")
        file_name, attempts = str(rows[0][0]), int(rows[0][1])
        if not FILE_OK.match(file_name):
            conn.rollback()
            return _end(root, entry, base, now, "refused", "the registry file name is not a plain name")
        checks = recheck(entry, {entry.table: attempts})
        bad = [c.name for c in checks if c.status != actions.PASS]
        if bad:
            conn.rollback()
            return _end(root, entry, base, now, "refused", "pre-conditions no longer pass: " + ", ".join(bad))
        cur.execute(SQL_RESET, (file_name,))
        if cur.rowcount != 1:
            conn.rollback()
            return _end(root, entry, base, now, "failed", f"the update changed {cur.rowcount} rows, expected 1")
        conn.commit()
    except Exception as exc:  # never show the text: it may hold a server or sign-in name
        try:
            if conn is not None:
                conn.rollback()
        except Exception:
            pass
        return _end(root, entry, base, now, "failed", "error: " + type(exc).__name__)
    finally:
        try:
            if conn is not None:
                conn.close()
        except Exception:
            pass
    return _end(
        root,
        entry,
        dict(base, file=file_name, was_attempts=attempts),
        now,
        "done",
        "file set to PENDING; the ETL retries it on its next run",
        rows=1,
    )


def _end(
    root: Path,
    entry: approval_queue.Entry,
    base: Mapping[str, Any],
    now: datetime,
    status: str,
    detail: str,
    rows: int = 0,
) -> Result:
    _log(
        root, dict(base, phase="result", status=status, detail=detail, rows=rows, at=now.isoformat(timespec="seconds"))
    )
    if status in ("done", "failed"):
        approval_queue.finish(root, entry.id, status == "done", detail, now)
    return Result(status, detail)
