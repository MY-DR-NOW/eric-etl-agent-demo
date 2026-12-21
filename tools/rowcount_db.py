"""Read-only SQL for the daily row counts (tools/run_row_counts.py).

Only SELECT statements. Values go in as parameters. The one thing built into the text is a table name, and only after it
passes the name check. pyodbc is imported only when a connection is made, so the rest of the project stays standard-library.

Errors are reported by kind only. The text of a database error can hold a server or login name, so it is never printed or
returned.
"""

from __future__ import annotations

import importlib
from datetime import date, datetime
from typing import Any, List, Optional, Set, Tuple

from watch.rowcounts import NAME_RE, LoadRow, like_pattern

REGISTRY_SQL = (
    "SELECT id, file_name, status, source_rows, final_rows, last_updated "
    "FROM dbo.ETL_FILE_REGISTRY WHERE file_name LIKE ? ESCAPE '\\'"
)
AUDIT_SQL = (
    "SELECT id, file_name, status, source_rows, final_rows, processed_at "
    "FROM dbo.ETL_AUDIT_LOG WHERE file_name LIKE ? ESCAPE '\\'"
)
REGISTRY_TABLES_SQL = "SELECT DISTINCT table_name FROM dbo.ETL_FILE_REGISTRY"
QUERY_TIMEOUT_SECONDS = 900


class DbError(Exception):
    """Carries a kind only: 'driver missing', 'login failed', 'query failed'."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


def prod_count_sql(prod_table: str) -> str:
    if not NAME_RE.match(prod_table):
        raise ValueError("table name has characters that are not allowed")
    return f"SELECT COUNT_BIG(*) FROM dbo.{prod_table}"


def connect(text: str, login_timeout: int = 10) -> Any:
    try:
        pyodbc = importlib.import_module("pyodbc")
    except ImportError:
        raise DbError("driver missing: pyodbc is not installed for this Python")
    try:
        conn = pyodbc.connect(text, timeout=login_timeout)
    except Exception:  # noqa: BLE001 - the error text can hold a server name; say nothing of it
        raise DbError("login failed")
    try:
        conn.timeout = QUERY_TIMEOUT_SECONDS
    except Exception:  # noqa: BLE001 - not every driver version exposes the query timeout
        pass
    return conn


def _rows(conn: Any, sql: str, params: Tuple[Any, ...] = ()) -> List[Any]:
    try:
        cur = conn.cursor()
        try:
            cur.execute(sql, params)
            return list(cur.fetchall())
        finally:
            cur.close()
    except Exception:  # noqa: BLE001 - kind only, see module docstring
        raise DbError("query failed")


def _load_rows(conn: Any, sql: str, token: str) -> List[LoadRow]:
    out: List[LoadRow] = []
    for r in _rows(conn, sql, (like_pattern(token),)):
        stamp: Optional[datetime] = r[5]
        if stamp is None:
            stamp = datetime(1900, 1, 1)
        out.append(
            LoadRow(
                row_id=int(r[0]),
                file_name=str(r[1]),
                status=str(r[2]).strip().upper(),
                source_rows=None if r[3] is None else int(r[3]),
                final_rows=None if r[4] is None else int(r[4]),
                stamp=stamp,
            )
        )
    return out


def registry_rows(conn: Any, token: str) -> List[LoadRow]:
    return _load_rows(conn, REGISTRY_SQL, token)


def audit_rows(conn: Any, token: str) -> List[LoadRow]:
    return _load_rows(conn, AUDIT_SQL, token)


def prod_rows(conn: Any, prod_table: str) -> int:
    rows = _rows(conn, prod_count_sql(prod_table))
    if not rows or rows[0][0] is None:
        raise DbError("query failed")
    return int(rows[0][0])


def registry_table_names(conn: Any) -> Set[str]:
    return {str(r[0]).strip() for r in _rows(conn, REGISTRY_TABLES_SQL) if r[0] is not None}


PRIMARY_KEY_SQL = (
    "SELECT kcu.COLUMN_NAME "
    "FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS AS tc "
    "JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE AS kcu "
    "ON kcu.CONSTRAINT_SCHEMA = tc.CONSTRAINT_SCHEMA AND kcu.CONSTRAINT_NAME = tc.CONSTRAINT_NAME "
    "WHERE tc.CONSTRAINT_TYPE = 'PRIMARY KEY' AND tc.TABLE_SCHEMA = 'dbo' AND tc.TABLE_NAME = ? "
    "ORDER BY kcu.ORDINAL_POSITION"
)


def primary_key(conn: Any, prod_table: str) -> Tuple[str, ...]:
    """The PROD table's primary key columns, in order. Empty when the table has no primary key. Catalog read only."""
    if not NAME_RE.match(prod_table):
        raise ValueError("table name has characters that are not allowed")
    return tuple(str(r[0]).strip() for r in _rows(conn, PRIMARY_KEY_SQL, (prod_table,)) if r[0] is not None)


MIN_DATE_SQL = "SELECT config_value FROM dbo.ETL_CONFIG WHERE config_key = 'MIN_DATE'"


def min_date(conn: Any) -> Optional[date]:
    """The ETL's MIN_DATE from ETL_CONFIG. None when the key is missing or not a yyyy-mm-dd date; the caller then skips
    nothing. Read only."""
    rows = _rows(conn, MIN_DATE_SQL)
    if not rows or rows[0][0] is None:
        return None
    try:
        return datetime.strptime(str(rows[0][0]).strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


def snapshot(rows: List[LoadRow]) -> Tuple[Tuple[int, str, Optional[int], Optional[int]], ...]:
    """What the registry said, for comparing two reads: a load that moved in between is not final yet."""
    return tuple((r.row_id, r.status, r.source_rows, r.final_rows) for r in rows)
