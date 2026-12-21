"""Daily row counts on the VM, counts only: SFTP files -> ETL registry -> ETL audit -> the PROD table.

    python tools/run_row_counts.py                      the daily run (Task Scheduler, through tools\\run_row_counts.bat)
    python tools/run_row_counts.py --check-connection   trial: each link reachable, no counts, no mail
    python tools/run_row_counts.py --dry-run            a full run: report written, no mail

Settings: C:\\ERIC_config\\row_counts.json (outside the install; template in vm/row_counts.example.json).
Connection: ERIC_READ_CONN, a machine setting holding the read-only login. Mail: watch/eric_mail.json (mode and SMTP block).
Reports and the per-file count cache: sandbox/rowcounts/. Nothing here writes to the ETL, its registry or its tables.
SQL history: when write_history is true, the run is also written to two monitoring tables in PROD (ERIC_ROW_COUNT_RUN and
ERIC_ROW_COUNT_TABLE) with the machine setting ERIC_HISTORY_CONN. Nothing else is written. See tools/rowcount_history.py.

Exit codes: 0 every table matches, or the check is switched off; 1 a table mismatches, errors or is still not final at the
stop time (mail sent); 2 the check could not run (mail sent when it can). The launcher reports only 2 to Task Scheduler.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Set

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import rowcount_db as db  # noqa: E402
from tools import rowcount_history as hist  # noqa: E402
from watch import mailer  # noqa: E402
from watch import rowcounts as rc  # noqa: E402

DEFAULT_CONFIG = Path("C:/ERIC_config/row_counts.json")
STATE_DIR = ROOT / "sandbox" / "rowcounts"
OUTBOX = ROOT / "sandbox" / "mail"
CACHE_FILE = STATE_DIR / "sftp_cache.json"
HISTORY_FILE = STATE_DIR / "history.jsonl"


def log(msg: str) -> None:
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def _unreadable(spec: rc.TableSpec, why: str) -> rc.TableResult:
    return rc.judge(spec, [], {}, {}, [], None, read_error=why)


def check_table(
    spec: rc.TableSpec, conn: object, cfg: rc.Config, root: Path, cache: rc.CountCache, now: datetime
) -> rc.TableResult:
    """One table, read in one pass: key columns, registry, audit, PROD, then the registry again. A registry that moved in
    between is not final."""
    try:
        pk = db.primary_key(conn, spec.prod_table)
    except db.DbError as e:
        return _unreadable(spec, f"could not read the key columns ({e.kind})")
    key_source = "PROD primary key" if pk else ("recon key" if spec.key else "no key found")
    spec = replace(spec, key=pk or spec.key)
    try:
        reg_before = db.registry_rows(conn, spec.token)
        aud_rows = db.audit_rows(conn, spec.token)
        prod = db.prod_rows(conn, spec.prod_table)
        reg_after = db.registry_rows(conn, spec.token)
    except db.DbError as e:
        return _unreadable(spec, f"could not read the database ({e.kind})")
    try:
        files = rc.sftp_snapshot(
            root,
            spec,
            cache,
            now,
            cfg.writing_minutes,
            {r.file_name for r in reg_after},
            cfg.grace_minutes,
        )
    except OSError:
        return _unreadable(spec, "could not list the SFTP folders")
    moved = db.snapshot(reg_before) != db.snapshot(reg_after)
    reg_rows = list(reg_after)
    if moved:  # a load changed the registry while it was read: wait for the next pass
        reg_rows.append(rc.LoadRow(0, spec.token, "MOVING", None, None, now))
    try:
        min_d = db.min_date(conn)
    except db.DbError:
        min_d = None  # not read: nothing is skipped, so a file before MIN_DATE is flagged rather than hidden
    return replace(
        rc.judge(spec, files, rc.fold(reg_after), rc.fold(aud_rows), reg_rows, prod, min_date=min_d),
        key_source=key_source,
    )


def _not_reached(spec: rc.TableSpec, why: str) -> rc.TableResult:
    return rc.TableResult(spec.token, spec.prod_table, rc.NOT_FINAL, (why,), 0, 0, 0, 0, None, None)


def run_daily(
    cfg: rc.Config,
    conn: object,
    root: Path,
    cache: rc.CountCache,
    now_fn: Callable[[], datetime] = datetime.now,
    sleep: Callable[[float], None] = time.sleep,
    stop_at: Optional[str] = None,
) -> Dict[str, rc.TableResult]:
    """Check every table, then keep checking the ones that are not final until the stop time. The count cache is saved as
    the run goes, so a run cut short by the stop time keeps its work for the next night."""
    day = now_fn()
    start = rc.at_time(day, cfg.start)
    stop = rc.at_time(day, stop_at or cfg.stop)
    if now_fn() < start:
        log(f"waiting until {cfg.start}")
        sleep(max(0.0, (start - now_fn()).total_seconds()))
    results: Dict[str, rc.TableResult] = {}
    pending = list(rc.TABLES)
    while True:
        reached: Set[str] = set()
        for n, spec in enumerate(pending, 1):
            if now_fn() >= stop:
                break
            results[spec.token] = check_table(spec, conn, cfg, root, cache, now_fn())
            reached.add(spec.token)
            if n % 10 == 0:
                cache.save()
        for spec in pending:
            if spec.token not in reached:
                results[spec.token] = _not_reached(spec, "not reached before the stop time")
        pending = [s for s in pending if results[s.token].status == rc.NOT_FINAL]
        if not pending:
            break
        nxt = now_fn() + timedelta(minutes=cfg.retry_minutes)
        if nxt >= stop:
            log(f"stop time reached with {len(pending)} table(s) not final")
            break
        log(f"{len(pending)} table(s) not final; next pass at {nxt:%H:%M}")
        sleep(max(0.0, (nxt - now_fn()).total_seconds()))
    cache.save(p for spec in rc.TABLES for p, _ in rc.list_sftp(root, spec.token))
    return results


def append_history(run_day: str, results: Sequence[rc.TableResult]) -> None:
    """One line per table per run in sandbox/rowcounts/history.jsonl: counts and results only, read by the weekly notes."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with HISTORY_FILE.open("a", encoding="utf-8") as fh:
        for r in results:
            fh.write(json.dumps(rc.history_row(run_day, r), sort_keys=True) + "\n")


def read_history() -> List[Dict[str, object]]:
    rows: List[Dict[str, object]] = []
    if not HISTORY_FILE.exists():
        return rows
    for line in HISTORY_FILE.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def write_report(results: Sequence[rc.TableResult], now: datetime, extra: Sequence[str]) -> Path:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    doc = {
        "run": now.isoformat(timespec="seconds"),
        "all_match": all(r.status == rc.OK for r in results),
        "registry_tables_not_in_check": list(extra),
        "tables": [
            {
                "table": r.token,
                "prod_table": r.prod_table,
                "result": r.status,
                "sftp_files": r.sftp_files,
                "sftp_rows": r.sftp_rows,
                "registry_source_rows": r.registry_source,
                "audit_source_rows": r.audit_source,
                "registry_final_rows": r.registry_final,
                "prod_rows": r.prod_rows,
                "reasons": list(r.reasons),
                "key_source": r.key_source,
            }
            for r in results
        ],
    }
    path = STATE_DIR / f"report_{now:%Y%m%d}.json"
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    (STATE_DIR / "last_run.json").write_text(
        json.dumps({"run": doc["run"], "all_match": doc["all_match"]}, indent=2), encoding="utf-8"
    )
    return path


def send(recipients: Sequence[str], subject: str, body: str, now: datetime, dry_run: bool) -> str:
    if dry_run:
        return "dry run: mail not sent"
    if not recipients:
        return "no recipients in row_counts.json: mail not sent"
    base = (
        mailer.load_settings()
    )  # mode and SMTP block from the ERIC mail settings; the recipients are this check's own
    settings = mailer.MailSettings(base.mode, tuple(recipients), base.send_on, base.smtp_config)
    return mailer.deliver(settings, subject, body, OUTBOX, now)


def folder_problem(path: Path) -> Optional[str]:
    """None when the folder opens and can be listed; otherwise a short reason. The reason holds no path and no system
    message (those carry the path): only a kind, or the error number."""
    try:
        with os.scandir(path):
            return None
    except PermissionError:
        return "access denied for the account running the task"
    except FileNotFoundError:
        return (
            "not found: sftp_root is wrong, or it is a drive letter, which a task does not have; "
            "use the full network path, the same as SOURCE_DIR in ETL_CONFIG"
        )
    except NotADirectoryError:
        return "sftp_root is not a folder"
    except OSError as e:
        return f"error {getattr(e, 'winerror', None) or e.errno}"


def fail(cfg: Optional[rc.Config], reason: str, now: datetime, dry_run: bool) -> int:
    log(f"could not run: {reason}")
    recipients = cfg.recipients if cfg else ()
    subject = f"[ERIC] ALERT Row counts {now:%Y-%m-%d}: the check did not run"
    body = (
        f"The daily row-count check did not run on {now:%Y-%m-%d %H:%M}.\n"
        f"Reason: {reason}.\nCounts only; nothing in the ETL was changed.\n"
    )
    log(send(recipients, subject, body, now, dry_run))
    return 2


def check_connection(cfg: Optional[rc.Config], text: str) -> int:
    ok = True

    def say(label: str, good: bool, detail: str = "") -> None:
        nonlocal ok
        ok = ok and good
        print(f"{'OK  ' if good else 'FAIL'} {label}{(': ' + detail) if detail else ''}")

    try:
        mailer.load_settings()
        say("mail settings readable", True)
    except (OSError, ValueError):
        say("mail settings readable", False, "watch/eric_mail.json is missing or not valid")
    root = Path(cfg.sftp_root) if cfg and cfg.sftp_root and not cfg.sftp_root.startswith(rc.PLACEHOLDER) else None
    say("SFTP folder set", root is not None, "" if root else "sftp_root is not set on this machine")
    if root is not None:
        problem = folder_problem(root)
        say("SFTP folder readable", problem is None, problem or "")
        if problem is None:
            say("SFTP files listed for one table", True, f"{len(rc.list_sftp(root, rc.TABLES[0].token))} file(s)")
    if not text:
        say("read-only connection set", False, "ERIC_READ_CONN is not set on this machine")
        return 2
    say("read-only connection set", True)
    try:
        conn = db.connect(text)
    except db.DbError as e:
        say("database login", False, e.kind)
        return 2
    try:
        names = db.registry_table_names(conn)
        say("registry readable", True, f"{len(names)} table name(s)")
        db.prod_rows(conn, rc.TABLES[0].prod_table)
        say("PROD count readable", True)
    except db.DbError as e:
        say("database query", False, e.kind)
        ok = False
    finally:
        conn.close()
    return 0 if ok else 2


def write_history_sql(
    started: datetime,
    ended: datetime,
    run_day: str,
    results: Sequence[rc.TableResult],
    cache: rc.CountCache,
    exit_code: int,
) -> str:
    """Write the run to the SQL history (two monitoring tables). Returns the log line. A failure here never changes the
    run, the mail or the exit code."""
    text = os.environ.get("ERIC_HISTORY_CONN", "").strip()
    if not text:
        return "history not written: ERIC_HISTORY_CONN is not set on this machine"
    try:
        conn = db.connect(text)
    except db.DbError as e:
        return f"history not written: {e.kind}"
    try:
        written = hist.write_run(conn, started, ended, run_day, results, cache.counted, cache.hits, exit_code)
    except db.DbError as e:
        return f"history not written: {e.kind}"
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001 - closing after an error is harmless
            pass
    return f"history written: {written} table rows, run {hist.run_key(started)}"


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Daily row counts, counts only.")
    ap.add_argument("--config", type=Path, default=Path(os.environ.get("ERIC_ROWCOUNT_CONFIG", str(DEFAULT_CONFIG))))
    ap.add_argument("--check-connection", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--stop", help="HH:MM: stop time for this run only (for a manual count of the first full pass)")
    a = ap.parse_args(argv)
    now = datetime.now()
    if a.stop is not None:
        try:
            datetime.strptime(a.stop, "%H:%M")
        except ValueError:
            log("--stop must be HH:MM")
            return 2

    problems = rc.valid_tables()
    if problems:
        log("table list: " + "; ".join(problems))
        return 2

    raw: object = None
    if a.config.exists():
        try:
            raw = json.loads(a.config.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return fail(None, "row_counts.json could not be read", now, a.dry_run)
    cfg: Optional[rc.Config] = None
    if raw is not None:
        try:
            cfg = rc.parse_config(raw)
        except rc.ConfigError as e:
            return fail(None, f"settings: {e}", now, a.dry_run)
    if a.check_connection:
        return check_connection(cfg, os.environ.get("ERIC_READ_CONN", "").strip())
    if cfg is None or not cfg.enabled:
        log("row counts are switched off (no row_counts.json, or enabled is false)")
        return 0

    problem = folder_problem(Path(cfg.sftp_root))
    if problem is not None:
        return fail(cfg, f"the SFTP folder could not be opened from this task ({problem})", now, a.dry_run)
    text = os.environ.get("ERIC_READ_CONN", "").strip()
    if not text:
        return fail(cfg, "the read-only connection is not set on this machine", now, a.dry_run)
    try:
        conn = db.connect(text)
    except db.DbError as e:
        return fail(cfg, e.kind, now, a.dry_run)
    try:
        cache = rc.CountCache(CACHE_FILE)
        results = run_daily(cfg, conn, Path(cfg.sftp_root), cache, stop_at=a.stop)
        known = {s.prod_table for s in rc.TABLES}
        try:
            extra = sorted(db.registry_table_names(conn) - known)
        except db.DbError:
            extra = []
    except OSError:
        return fail(cfg, "the SFTP folder could not be read", now, a.dry_run)
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001 - closing twice or after an error is harmless
            pass

    ordered = [results[s.token] for s in rc.TABLES]
    for r in ordered:
        if r.status == rc.ERROR:
            log(f"{r.token} not counted: {'; '.join(r.reasons)}")
    report = write_report(ordered, now, extra)
    log(f"report written: {report.name}")
    run_day = now.strftime("%Y-%m-%d")
    if not a.dry_run:
        append_history(run_day, ordered)
    notes = rc.key_notes(ordered)
    if now.weekday() == 4:  # Friday: the week's summary goes in the mail
        notes = notes + [""] + rc.weekly_notes(read_history(), run_day)
    subject, body = rc.render_mail(run_day, ordered, extra, notes)
    log(send(cfg.recipients, subject, body, now, a.dry_run))
    bad = [r for r in ordered if r.status != rc.OK]
    log(f"done: {len(ordered) - len(bad)} of {len(ordered)} tables match")
    exit_code = 0 if not bad else 1
    if cfg.write_history and not a.dry_run:
        log(write_history_sql(now, datetime.now(), run_day, ordered, cache, exit_code))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
