"""ETL Pulse: Eric's every-15-minutes look at every part of the EPIC ETL, not just the morning files.

Input is a small snapshot (tools/pulse_collect.py builds it on the VM) that holds only times, counts, table names and fixed words:
never a log message, a SQL text or a field value. Output is a list of alerts, each with a stable key so a problem is mailed once
and a later, different problem is mailed again. Pure and deterministic: no files, no network, no clock (the snapshot carries "now").

Processes watched, in the order the day runs:
  SFTP     the Epic SFTP downloader logs (did it run today, did files fail, did anything new arrive)
  AUDIT    the file audit's events.jsonl (is it keeping up with the downloads)
  GATE     the morning gate's state (was the morning set loaded by the deadline)
  LOADS    the ETL log (failed tables, failed runs, every row flagged bad, log quiet while a run holds the lock)
  LOCK     the ETL lock file (heartbeat stale = the run died and blocks every other run; very long runs)
  SCHEMA   the schema check lines (STG and PROD)
  REFRESH  the afternoon refresh poller (silent, cutoff alert, a refresh that failed)
  FORMAT   the ETL log's shape (a new pipeline version that writes lines Eric cannot read is itself an alert)

Levels: CRITICAL (a person should act now), WARN (look today). Thresholds live in DEFAULTS and can be overridden by
watch/pulse_rules.json, so tuning never needs a code change.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from watch import calendar, forecast

CRITICAL = "CRITICAL"
WARN = "WARN"
OK = "OK"
UNKNOWN = "UNKNOWN"
LEVEL_RANK = {OK: 0, UNKNOWN: 1, WARN: 2, CRITICAL: 3}

PROCESSES: Tuple[Tuple[str, str], ...] = (
    ("SFTP", "SFTP downloads"),
    ("AUDIT", "File audit"),
    ("GATE", "Morning gate"),
    ("LOADS", "Table loads"),
    ("LOCK", "ETL lock"),
    ("SCHEMA", "Schema check"),
    ("REFRESH", "Afternoon refresh"),
    ("FORMAT", "ETL log format"),
)

DEFAULTS: Dict[str, Any] = {
    "sftp_due": "07:00",  # a downloader log for today should exist by then
    "sftp_nothing_new_after": "09:30",  # every run today downloaded 0 files
    "sftp_incomplete_minutes": 45,  # newest log not finished and not written for this long
    "audit_behind_minutes": 30,  # downloads newer than the audit's last write by this much
    "audit_window": ["05:30", "19:30"],
    "gate_warn_weekday": "09:30",
    "gate_critical_weekday": "12:00",
    "gate_warn_weekend": "11:00",
    "gate_critical_weekend": "14:00",
    "etl_silent_after_weekday": "10:00",  # no ETL log line at all today
    "etl_quiet_minutes": 60,  # lock held and fresh, but no log line for this long
    "lock_stale_minutes": 20,  # the running ETL rewrites the lock about every 5 minutes
    "long_run_hours": 5,
    "bad_share_warn": 1.0,  # bad rows / source rows at or above this share
    "poller_window": ["09:00", "20:00"],
    "poller_silent_minutes": 20,
    "format_min_lines": 50,
    "behind_minutes_min": 30,  # early warning: this many minutes after the usual first load, with none yet
    "format_unreadable_share": 0.5,
    "warn_mail_hours": ["06:00", "20:00"],  # WARN mails only inside these hours; CRITICAL at any hour
}


@dataclass(frozen=True)
class Alert:
    key: str  # stable: the same problem keeps the same key, so it is mailed once
    level: str
    process: str
    title: str
    detail: str
    todo: str
    cause: str = ""  # one fixed word from the collector (e.g. REQUEST_LIMIT); "" when not known


def _hm(text: str) -> time:
    h, m = str(text).split(":")
    return time(int(h), int(m))


def _ts(text: Any) -> Optional[datetime]:
    if not text:
        return None
    try:
        return datetime.fromisoformat(str(text).replace(" ", "T"))
    except ValueError:
        return None


def _mins(a: datetime, b: datetime) -> int:
    return int((a - b).total_seconds() // 60)


def _names(items: Sequence[str], limit: int = 5) -> str:
    items = list(items)
    more = f" and {len(items) - limit} more" if len(items) > limit else ""
    return ", ".join(items[:limit]) + more


def rules_with(overrides: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    r = dict(DEFAULTS)
    for k, v in (overrides or {}).items():
        if k in DEFAULTS:
            r[k] = v
    return r


def _at(now: datetime, hm: str) -> datetime:
    return datetime.combine(now.date(), _hm(hm))


def _in_window(now: datetime, window: Sequence[str]) -> bool:
    return _hm(window[0]) <= now.time() < _hm(window[1])


# ---- one function per process; each returns its alerts -----------------------------------------------------------


def check_sftp(s: Dict[str, Any], now: datetime, r: Dict[str, Any]) -> List[Alert]:
    if not s.get("readable"):
        return [
            Alert(
                f"SOURCE:SFTP:{now.date()}",
                WARN,
                "SFTP",
                "Eric cannot read the downloader logs",
                "The SFTP log folder was not readable from the VM.",
                "Check the share sign-in for Eric's task.",
            )
        ]
    runs = [x for x in s.get("runs_today", []) if isinstance(x, dict)]
    out: List[Alert] = []
    if not runs and now >= _at(now, r["sftp_due"]):
        out.append(
            Alert(
                f"SFTP_NOT_RUN:{now.date()}",
                CRITICAL,
                "SFTP",
                "SFTP downloader has not run today",
                f"No downloader log for today by {r['sftp_due']}.",
                "Check the downloader task on its host; the morning load depends on it.",
            )
        )
    for x in runs:
        if int(x.get("failed") or 0) > 0:
            out.append(
                Alert(
                    f"SFTP_FAILED:{x.get('name')}",
                    WARN,
                    "SFTP",
                    "Downloader reported failed files",
                    f"{x.get('name')}: {x.get('failed')} failed, {x.get('downloaded')} downloaded.",
                    "Read the failed lines in that downloader log.",
                )
            )
    if runs and now >= _at(now, r["sftp_nothing_new_after"]):
        known = [x for x in runs if x.get("downloaded") is not None]
        if known and all(int(x.get("downloaded") or 0) == 0 for x in known):
            out.append(
                Alert(
                    f"SFTP_NOTHING_NEW:{now.date()}",
                    WARN,
                    "SFTP",
                    "No new files downloaded today",
                    f"{len(known)} downloader run(s) today, 0 new files in each.",
                    "Epic may not have sent today's extracts; check with the feed owner.",
                )
            )
    if runs:
        newest = max(runs, key=lambda x: str(x.get("mtime")))
        mt = _ts(newest.get("mtime"))
        if mt and not newest.get("completed") and _mins(now, mt) >= int(r["sftp_incomplete_minutes"]):
            out.append(
                Alert(
                    f"SFTP_INCOMPLETE:{newest.get('name')}",
                    WARN,
                    "SFTP",
                    "Downloader run did not finish",
                    f"{newest.get('name')} has no 'Completed' line and was last written {_mins(now, mt)} min ago.",
                    "The downloader may have stopped mid-run; check its task.",
                )
            )
    return out


def check_audit(a: Dict[str, Any], sftp: Dict[str, Any], now: datetime, r: Dict[str, Any]) -> List[Alert]:
    if not a.get("readable"):
        return [
            Alert(
                f"SOURCE:AUDIT:{now.date()}",
                WARN,
                "AUDIT",
                "Eric cannot read the file audit log",
                "events.jsonl was not readable.",
                "Check the EPIC File Audit task and its folder.",
            )
        ]
    if not _in_window(now, r["audit_window"]):
        return []
    audit_mt = _ts(a.get("mtime"))
    newest_dl: Optional[datetime] = None
    for x in sftp.get("runs_today", []) or []:
        mt = _ts(x.get("mtime"))
        if mt and int(x.get("downloaded") or 0) > 0 and (newest_dl is None or mt > newest_dl):
            newest_dl = mt
    if (
        audit_mt
        and newest_dl
        and _mins(newest_dl, audit_mt) >= int(r["audit_behind_minutes"])
        and _mins(now, newest_dl) >= int(r["audit_behind_minutes"])
    ):
        return [
            Alert(
                f"AUDIT_BEHIND:{now.date()}",
                WARN,
                "AUDIT",
                "File audit is not keeping up",
                f"New files were downloaded at {newest_dl:%H:%M} but the audit last wrote at {audit_mt:%H:%M}.",
                "Check the EPIC File Audit task (last result, share sign-in).",
            )
        ]
    return []


def check_gate(g: Dict[str, Any], now: datetime, r: Dict[str, Any]) -> List[Alert]:
    if not g.get("readable"):
        return [
            Alert(
                f"SOURCE:GATE:{now.date()}",
                WARN,
                "GATE",
                "Eric cannot read the morning gate state",
                "etl_load_state.json was not readable.",
                "Check the morning gate folder.",
            )
        ]
    if "MORNING_LOADED" in (g.get("mailed_today") or []):
        return []
    weekend = calendar.is_weekend_like(now.date())
    warn_at = _at(now, r["gate_warn_weekend" if weekend else "gate_warn_weekday"])
    crit_at = _at(now, r["gate_critical_weekend" if weekend else "gate_critical_weekday"])
    if now >= crit_at:
        return [
            Alert(
                f"MORNING_NOT_LOADED:{now.date()}",
                CRITICAL,
                "GATE",
                "Morning tables not all loaded",
                f"No 'all loaded' record for today by {crit_at:%H:%M}.",
                "Run the load watch check and load the missing tables.",
            )
        ]
    if now >= warn_at:
        return [
            Alert(
                f"MORNING_LATE:{now.date()}",
                WARN,
                "GATE",
                "Morning load is running late",
                f"No 'all loaded' record for today by {warn_at:%H:%M}.",
                "Watch the morning load; nothing to do yet.",
            )
        ]
    return []


def check_loads(e: Dict[str, Any], lock: Dict[str, Any], now: datetime, r: Dict[str, Any]) -> List[Alert]:
    if not e.get("readable"):
        return [
            Alert(
                f"SOURCE:LOADS:{now.date()}",
                CRITICAL,
                "LOADS",
                "Eric cannot read the ETL log",
                "etl_log.csv was not readable.",
                "Check that the ETL log path exists on the VM.",
            )
        ]
    out: List[Alert] = []
    loaded = [x for x in e.get("loaded", []) if isinstance(x, dict)]
    for f in e.get("failed", []) or []:
        later = [x for x in loaded if x.get("table") == f.get("table") and str(x.get("ts")) > str(f.get("ts"))]
        if not later:
            cause = str(f.get("cause") or "")
            if not re.fullmatch(r"[A-Z_]{1,40}", cause):
                cause = ""
            out.append(
                Alert(
                    f"LOAD_FAILED:{f.get('table')}:{now.date()}",
                    CRITICAL,
                    "LOADS",
                    f"Table failed to load: {f.get('table')}",
                    f"Failed at {str(f.get('ts'))[11:16]} and not loaded since."
                    + (f" Cause: {cause}." if cause else ""),
                    "Read the FAILED line in etl_log.csv on the VM, then reload the table.",
                    cause,
                )
            )
    for run in e.get("runs", []) or []:
        failed = int(run.get("failed") or 0)
        if run.get("status") != "SUCCESS" or failed > 0:
            out.append(
                Alert(
                    f"RUN_FAILED:{run.get('run_id')}",
                    CRITICAL,
                    "LOADS",
                    f"ETL run {run.get('run_id')} finished with failures",
                    f"{run.get('success')} success, {failed} failed, {run.get('skipped')} skipped "
                    f"(status {run.get('status')}).",
                    "Find the failed tables in etl_log.csv and reload them.",
                )
            )
    share = float(r["bad_share_warn"])
    bad_all = [
        str(x.get("table"))
        for x in loaded
        if int(x.get("src") or 0) > 0 and int(x.get("bad") or 0) >= share * int(x.get("src") or 0)
    ]
    if bad_all:
        out.append(
            Alert(
                f"BAD_ROWS:{now.date()}:{len(bad_all)}",
                WARN,
                "LOADS",
                f"Every row flagged bad in {len(bad_all)} load(s) today",
                f"bad count equals the source count: {_names(sorted(set(bad_all)))}.",
                "Check whether the bad count is real before trusting these tables (see ETL-035).",
            )
        )
    last = _ts(e.get("last_line"))
    lock_mt = _ts(lock.get("mtime"))
    if lock.get("present") and last and lock_mt and _mins(now, lock_mt) < int(r["lock_stale_minutes"]):
        quiet = _mins(now, last)
        if quiet >= int(r["etl_quiet_minutes"]):
            out.append(
                Alert(
                    f"ETL_QUIET:{last:%Y-%m-%dT%H:%M}",
                    WARN,
                    "LOADS",
                    "ETL run is alive but writing nothing",
                    f"The lock ({lock.get('label')}) is fresh, but the ETL log has been quiet for {quiet} min.",
                    "A long table may be loading; if it stays quiet, check the running process.",
                )
            )
    if (
        not calendar.is_weekend_like(now.date())
        and now >= _at(now, r["etl_silent_after_weekday"])
        and int(e.get("lines_today") or 0) == 0
    ):
        out.append(
            Alert(
                f"ETL_SILENT:{now.date()}",
                CRITICAL,
                "LOADS",
                "No ETL activity today",
                f"The ETL log has no line for today by {r['etl_silent_after_weekday']}.",
                "Check the night ETL and the morning ETL tasks.",
            )
        )
    return out


def lock_context(lock: Dict[str, Any], etl: Dict[str, Any], mt: Optional[datetime]) -> str:
    """Names, times and counts that say what the run was doing when the lock stopped refreshing. Never log text."""
    parts: List[str] = []
    start = _ts(lock.get("started"))
    if start:
        parts.append(f"The run started at {start:%H:%M}.")
    loaded = [(t, x) for x in etl.get("loaded") or [] for t in [_ts(x.get("ts"))] if t]
    if start:
        since = [(t, x) for t, x in loaded if t >= start]
        parts.append(f"{len(since)} table(s) loaded since it started.")
    before = [(t, x) for t, x in loaded if mt is None or t <= mt]
    if before:
        t, x = max(before, key=lambda p: p[0])
        parts.append(f"The last table loaded before the lock stopped refreshing was {x.get('table')} at {t:%H:%M}.")
    elif loaded:
        parts.append("No table loaded before the lock stopped refreshing.")
    failed = [x for x in etl.get("failed") or [] if _ts(x.get("ts")) and (not start or _ts(x.get("ts")) >= start)]  # type: ignore[operator]
    if failed:
        names = ", ".join(str(x.get("table")) for x in failed[:3])
        parts.append(f"Failures since the start: {names}{' and more' if len(failed) > 3 else ''}.")
    last = _ts(etl.get("last_line"))
    if last:
        parts.append(f"The last ETL log line was at {last:%H:%M}.")
    return " ".join(parts)


def check_lock(
    lock: Dict[str, Any], now: datetime, r: Dict[str, Any], etl: Optional[Dict[str, Any]] = None
) -> List[Alert]:
    if not lock.get("present"):
        return []
    out: List[Alert] = []
    mt = _ts(lock.get("mtime"))
    if mt and _mins(now, mt) >= int(r["lock_stale_minutes"]):
        out.append(
            Alert(
                f"LOCK_STALE:{mt:%Y-%m-%dT%H:%M}",
                CRITICAL,
                "LOCK",
                "ETL lock is stale",
                f"The lock ({lock.get('label')}) was last refreshed {_mins(now, mt)} min ago. "
                "The run that holds it has probably stopped, and every other ETL run is blocked. "
                + lock_context(lock, etl or {}, mt),
                "Check whether the run is still alive before clearing the lock.",
            )
        )
    start = _ts(lock.get("started"))
    if start and (now - start) >= timedelta(hours=float(r["long_run_hours"])):
        out.append(
            Alert(
                f"LONG_RUN:{start:%Y-%m-%dT%H:%M}",
                WARN,
                "LOCK",
                "ETL run is taking very long",
                f"The {lock.get('label')} run has held the lock since {start:%H:%M} "
                f"({int((now - start).total_seconds() // 3600)} h).",
                "Check which table it is on; later runs wait for it.",
            )
        )
    return out


def check_schema(e: Dict[str, Any], now: datetime) -> List[Alert]:
    return [
        Alert(
            f"SCHEMA:{x.get('target')}:{now.date()}",
            CRITICAL,
            "SCHEMA",
            f"Schema check failed for {x.get('target')}",
            f"Schema check at {str(x.get('ts'))[11:16]}: {x.get('status')}.",
            "Tables may be missing in that database; check before the next load.",
        )
        for x in e.get("schema", []) or []
        if x.get("status") != "SUCCESS"
    ]


def check_refresh(
    p: Dict[str, Any], lock: Dict[str, Any], known_failed: Sequence[int], now: datetime, r: Dict[str, Any]
) -> List[Alert]:
    if not p.get("readable"):
        return [
            Alert(
                f"SOURCE:REFRESH:{now.date()}",
                WARN,
                "REFRESH",
                "Eric cannot read the afternoon poller",
                "poller.log or state.json was not readable.",
                "Check C:\\ETL_PROJECT\\afternoon.",
            )
        ]
    out: List[Alert] = []
    for lid in p.get("failed_loads", []) or []:
        if int(lid) not in set(int(k) for k in known_failed):
            out.append(
                Alert(
                    f"REFRESH_FAILED:{lid}",
                    CRITICAL,
                    "REFRESH",
                    f"Afternoon refresh failed for load {lid}",
                    "The poller marked this load failed; it is not retried automatically.",
                    "Read poller.log, fix the cause, then rerun the refresh by hand.",
                )
            )
    if int((p.get("results_today") or {}).get("ALERT", 0)) > 0:
        out.append(
            Alert(
                f"REFRESH_CUTOFF:{now.date()}",
                WARN,
                "REFRESH",
                "Afternoon refresh cutoff passed",
                "No finished encounter load by the cutoff, so the afternoon refresh has not run.",
                "Check the encounter load (MDN_ENCOUNTER_LOAD).",
            )
        )
    last = _ts(p.get("last_line"))
    refreshing = bool(lock.get("present")) and "afternoon" in str(lock.get("label"))
    if (
        _in_window(now, r["poller_window"])
        and not refreshing
        and last
        and _mins(now, last) >= int(r["poller_silent_minutes"])
    ):
        out.append(
            Alert(
                f"POLLER_SILENT:{last:%Y-%m-%dT%H:%M}",
                WARN,
                "REFRESH",
                "Afternoon poller is silent",
                f"No poller tick for {_mins(now, last)} min and no refresh is running.",
                "Check the EPIC Afternoon Refresh Poller task.",
            )
        )
    return out


def check_format(e: Dict[str, Any], now: datetime, r: Dict[str, Any]) -> List[Alert]:
    lines = int(e.get("lines_today") or 0) + int(e.get("unparsed_today") or 0)
    bad = int(e.get("unparsed_today") or 0)
    if lines >= int(r["format_min_lines"]) and bad >= float(r["format_unreadable_share"]) * lines:
        return [
            Alert(
                f"FORMAT:{now.date()}",
                CRITICAL,
                "FORMAT",
                "ETL log format changed",
                f"{bad} of {lines} log lines today are in a shape Eric cannot read. Eric is partly blind "
                "until its reader is updated.",
                "Expected after a pipeline release: update Eric's reader the same day.",
            )
        ]
    return []


def check_forecast(
    snap: Dict[str, Any], history: Sequence[Dict[str, Any]], now: datetime, r: Dict[str, Any]
) -> List[Alert]:
    """Early warning: the first download or table load of the morning has not happened, and it is later than usual."""
    out: List[Alert] = []
    got = forecast.marks(snap)
    for key, process, what, todo in (
        (
            "sftp_first",
            "SFTP",
            "download",
            "Check the downloader task and its log, then tell the report owners if it stays late.",
        ),
        (
            "load_first",
            "LOADS",
            "table load",
            "Check the ETL tasks and the lock; tell the report owners if the morning is late.",
        ),
    ):
        if got.get(key):
            continue
        usual = forecast.usual(history, now.date(), key)
        if usual is None:
            continue
        median, late = usual
        threshold = max(late, median + int(r["behind_minutes_min"]))
        if now.hour * 60 + now.minute < threshold:
            continue
        out.append(
            Alert(
                f"BEHIND:{key}:{now.date()}",
                WARN,
                process,
                f"No morning {what} yet, behind the usual time",
                f"Nothing by {now:%H:%M}. Usual first {what} {forecast.min_to_hm(median)}, "
                f"late after {forecast.min_to_hm(late)}.",
                todo,
            )
        )
    return out


def check_columns(
    snap: Dict[str, Any], remembered: Dict[str, List[str]], now: datetime, r: Dict[str, Any]
) -> List[Alert]:
    """Today's column names against the last ones seen on a normal day. Names only, at most five added and five removed."""
    out: List[Alert] = []
    files = ((snap.get("headers") or {}).get("files") or {}) if isinstance(snap.get("headers"), dict) else {}
    for table, info in sorted(files.items()):
        if not info.get("names_ok") or table not in remembered:
            continue
        now_cols, before = list(info.get("columns") or []), list(remembered[table])
        if now_cols == before:
            continue
        added = [c for c in now_cols if c not in before]
        removed = [c for c in before if c not in now_cols]
        out.append(
            Alert(
                f"COLUMNS:{table}:{now.date()}",
                WARN,
                "LOADS",
                f"Columns changed in {table}",
                f"{len(now_cols)} column(s) now, {len(before)} before. Added: {_names(added) or 'none'}. "
                f"Removed: {_names(removed) or 'none'}.",
                "Compare the file's columns with the table before trusting its load (see ETL-051, ETL-054, ETL-055).",
            )
        )
    return out


def judge(
    snapshot: Dict[str, Any],
    known_failed: Sequence[int] = (),
    overrides: Optional[Dict[str, Any]] = None,
    history: Sequence[Dict[str, Any]] = (),
    remembered_columns: Optional[Dict[str, List[str]]] = None,
) -> List[Alert]:
    """Every alert for this snapshot, most severe first. history (earlier days) is used only by the early warning."""
    r = rules_with(overrides)
    now = _ts(snapshot.get("now")) or datetime.now()
    etl = snapshot.get("etl") or {}
    lock = snapshot.get("lock") or {}
    sftp = snapshot.get("sftp") or {}
    alerts = (
        check_sftp(sftp, now, r)
        + check_audit(snapshot.get("audit") or {}, sftp, now, r)
        + check_gate(snapshot.get("gate") or {}, now, r)
        + check_loads(etl, lock, now, r)
        + check_lock(lock, now, r, etl)
        + check_schema(etl, now)
        + check_refresh(snapshot.get("poller") or {}, lock, known_failed, now, r)
        + check_format(etl, now, r)
        + check_forecast(snapshot, history, now, r)
        + check_columns(snapshot, remembered_columns or {}, now, r)
    )
    return sorted(alerts, key=lambda a: (-LEVEL_RANK[a.level], a.process, a.key))


def process_status(snapshot: Dict[str, Any], alerts: Sequence[Alert]) -> Dict[str, str]:
    """OK / WARN / CRITICAL per process, or UNKNOWN when its source was not in the snapshot."""
    present = {
        "SFTP": "sftp",
        "AUDIT": "audit",
        "GATE": "gate",
        "LOADS": "etl",
        "LOCK": "lock",
        "SCHEMA": "etl",
        "REFRESH": "poller",
        "FORMAT": "etl",
    }
    out: Dict[str, str] = {}
    for code, _ in PROCESSES:
        part = snapshot.get(present[code])
        level = OK if isinstance(part, dict) and (part.get("readable", True)) else UNKNOWN
        for a in alerts:
            if a.process == code and LEVEL_RANK[a.level] > LEVEL_RANK[level]:
                level = a.level
        out[code] = level
    return out


def mail_now(alert: Alert, now: datetime, overrides: Optional[Dict[str, Any]] = None) -> bool:
    """CRITICAL is mailed at any hour; WARN only inside warn_mail_hours."""
    return alert.level == CRITICAL or _in_window(now, rules_with(overrides)["warn_mail_hours"])
