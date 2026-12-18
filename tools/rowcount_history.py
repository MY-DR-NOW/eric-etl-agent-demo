"""Writes each run's results to two monitoring tables in PROD: the SQL row-count history. Counts only.

    dbo.ERIC_ROW_COUNT_RUN    one row per run
    dbo.ERIC_ROW_COUNT_TABLE  one row per table per run

This is the only write ERIC makes to the database, and it touches only these two tables. The connection string comes from
the machine setting ERIC_HISTORY_CONN (the ETL login already on the VM, approved by Amaan 12/18 as an exception to "ERIC never
writes to the ETL"; see docs/row-counts.md). Nothing is read from the ETL tables and nothing in them is changed.

A run is written in one transaction. Its own rows are deleted first, so writing the same run again never doubles them.
Errors are reported by kind only, as in tools/rowcount_db.py: the text of a database error can hold a server or login name.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, List, Optional, Sequence, Tuple

from tools.rowcount_db import DbError
from watch import rowcounts as rc

RUN_TABLE = "dbo.ERIC_ROW_COUNT_RUN"
TABLE_TABLE = "dbo.ERIC_ROW_COUNT_TABLE"
REASON_CHARS = 4000

DELETE_TABLE_ROWS = f"DELETE FROM {TABLE_TABLE} WHERE run_key = ?"
DELETE_RUN = f"DELETE FROM {RUN_TABLE} WHERE run_key = ?"
INSERT_RUN = (
    f"INSERT INTO {RUN_TABLE} (run_key, run_day, started_at, ended_at, tables_total, tables_ok, "
    "tables_mismatch, tables_error, tables_not_final, files_counted, files_from_cache, exit_code) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)
INSERT_TABLE = (
    f"INSERT INTO {TABLE_TABLE} (run_key, run_day, table_token, prod_table, result, sftp_files, sftp_rows, "
    "registry_rows, audit_rows, registry_final, prod_rows, key_source, reason_count, reasons) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)


def run_key(started: datetime) -> str:
    """The run's key: its start time, e.g. 20261218T120000. One run, one key."""
    return started.strftime("%Y%m%dT%H%M%S")


def reasons_text(reasons: Sequence[str]) -> Optional[str]:
    text = "; ".join(reasons)
    return text[:REASON_CHARS] if text else None


def run_values(
    started: datetime,
    ended: datetime,
    run_day: str,
    results: Sequence[rc.TableResult],
    files_counted: int,
    files_from_cache: int,
    exit_code: int,
) -> Tuple[Any, ...]:
    count = {
        status: sum(1 for r in results if r.status == status) for status in (rc.OK, rc.MISMATCH, rc.ERROR, rc.NOT_FINAL)
    }
    return (
        run_key(started),
        date.fromisoformat(run_day),
        started,
        ended,
        len(results),
        count[rc.OK],
        count[rc.MISMATCH],
        count[rc.ERROR],
        count[rc.NOT_FINAL],
        files_counted,
        files_from_cache,
        exit_code,
    )


def table_values(key: str, run_day: str, results: Sequence[rc.TableResult]) -> List[Tuple[Any, ...]]:
    day = date.fromisoformat(run_day)
    rows = []
    for r in results:
        rows.append(
            (
                key,
                day,
                r.token,
                r.prod_table,
                r.status,
                r.sftp_files,
                r.sftp_rows,
                r.registry_source,
                r.audit_source,
                r.registry_final,
                r.prod_rows,
                r.key_source or None,
                len(r.reasons),
                reasons_text(r.reasons),
            )
        )
    return rows


def write_run(
    conn: Any,
    started: datetime,
    ended: datetime,
    run_day: str,
    results: Sequence[rc.TableResult],
    files_counted: int,
    files_from_cache: int,
    exit_code: int,
) -> int:
    """Write one run and its tables in one transaction. Returns the number of table rows written."""
    key = run_key(started)
    run = run_values(started, ended, run_day, results, files_counted, files_from_cache, exit_code)
    tables = table_values(key, run_day, results)
    try:
        cur = conn.cursor()
        try:
            cur.execute(DELETE_TABLE_ROWS, (key,))
            cur.execute(DELETE_RUN, (key,))
            cur.execute(INSERT_RUN, run)
            cur.executemany(INSERT_TABLE, tables)
        finally:
            cur.close()
        conn.commit()
    except Exception:  # noqa: BLE001 - kind only; the error text can hold a server or login name
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001 - a failed rollback is reported the same way
            pass
        raise DbError("history write failed")
    return len(tables)
