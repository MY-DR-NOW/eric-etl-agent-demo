"""SQL Server load target: the same flow as the SQLite pipeline, in a scratch schema.

Not used by `python -m etl.eric` (that process has no network by design). This is the load step Eric will use in shadow mode, and
it is tested against a DEV database inside a throw-away schema.

Safety rules built into the code:
- Every table lives in a schema named `eric_<something>`. Any other schema name (dbo, a real one) is refused, so this code cannot
  write to an existing table.
- Values are always sent as parameters, never joined into SQL text. Only the schema name (checked) and fixed column names are.
- One transaction per file: staging history, merge, registry and audit commit together or not at all (stronger than the SQLite
  version, which stages to a second database first).
- The caller owns the connection and its sign-in; nothing here stores a credential. `pyodbc` is imported only when needed, so the
  rest of the project stays standard-library only.
"""

from __future__ import annotations

import importlib
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from etl.pipeline import (
    COLUMNS,
    INTEGER_COLUMNS,
    KEY_COLUMNS,
    FileResult,
    ParsedFile,
    RunSummary,
    _now,
    _sha256,
    discover,
    parse_file,
)

SCHEMA_RE = re.compile(r"^eric_[a-z0-9_]{1,40}$")
TABLES = (
    "etl_pipeline_run",
    "etl_file_registry",
    "etl_audit_log",
    "etl_rejected_row",
    "stg_patient_measure",
    "patient_measure",
)


def check_schema(name: str) -> str:
    """Return the name if it is an allowed scratch schema, else raise. The only gate between this code and real tables."""
    if not isinstance(name, str) or not SCHEMA_RE.match(name):
        raise ValueError("schema name must match eric_[a-z0-9_]{1,40}; any other schema is refused")
    return name


def _driver() -> Any:
    return importlib.import_module("pyodbc")


def connect_interactive(server: str, database: str) -> Any:
    """One Entra sign-in (a window opens). Reuse the connection: each new connection asks for sign-in again."""
    conn_str = (
        "Driver={ODBC Driver 18 for SQL Server};"
        f"Server={server};Database={database};"
        "Authentication=ActiveDirectoryInteractive;Encrypt=yes;Connection Timeout=60"
    )
    return _driver().connect(conn_str, autocommit=False)


# ---------------------------------------------------------------- schema
def _col_defs() -> str:
    parts = []
    for c in COLUMNS:
        if c in INTEGER_COLUMNS:
            parts.append(f"[{c}] INT NULL")
        elif c in KEY_COLUMNS:
            parts.append(f"[{c}] NVARCHAR(100) NOT NULL")
        elif c == "As_Of_Date":
            parts.append(f"[{c}] NVARCHAR(10) NOT NULL")
        else:
            parts.append(f"[{c}] NVARCHAR(MAX) NULL")
    return ",\n    ".join(parts)


def schema_statements(schema: str) -> List[str]:
    s = check_schema(schema)
    cols = _col_defs()

    def create(table: str, body: str) -> str:
        return f"IF OBJECT_ID(N'[{s}].[{table}]', N'U') IS NULL CREATE TABLE [{s}].[{table}] ({body})"

    return [
        f"IF SCHEMA_ID(N'{s}') IS NULL EXEC(N'CREATE SCHEMA [{s}]')",
        create(
            "etl_pipeline_run",
            "run_id INT IDENTITY(1,1) PRIMARY KEY, run_start NVARCHAR(40) NOT NULL, run_end NVARCHAR(40) NULL,"
            " status NVARCHAR(20) NOT NULL, total_files INT NOT NULL DEFAULT 0, success_count INT NOT NULL DEFAULT 0,"
            " fail_count INT NOT NULL DEFAULT 0, skip_count INT NOT NULL DEFAULT 0",
        ),
        create(
            "etl_file_registry",
            "file_hash NVARCHAR(64) NOT NULL PRIMARY KEY, file_name NVARCHAR(260) NOT NULL, status NVARCHAR(20) NOT NULL,"
            " source_rows INT NULL, bad_rows INT NULL, run_id INT NULL, last_updated NVARCHAR(40) NOT NULL",
        ),
        create(
            "etl_audit_log",
            "audit_id INT IDENTITY(1,1) PRIMARY KEY, run_id INT NOT NULL, file_name NVARCHAR(260) NOT NULL,"
            " status NVARCHAR(20) NOT NULL, source_rows INT NULL, bad_rows INT NULL, rows_inserted INT NULL,"
            " rows_updated INT NULL, message NVARCHAR(4000) NULL, processed_at NVARCHAR(40) NOT NULL",
        ),
        create(
            "etl_rejected_row",
            "run_id INT NOT NULL, file_name NVARCHAR(260) NOT NULL, line_no INT NOT NULL, reason NVARCHAR(400) NOT NULL",
        ),
        create(
            "stg_patient_measure",
            f"{cols}, source_file NVARCHAR(260) NOT NULL, run_id INT NOT NULL, loaded_at NVARCHAR(40) NOT NULL",
        ),
        create(
            "patient_measure",
            f"{cols}, source_file NVARCHAR(260) NOT NULL, loaded_at NVARCHAR(40) NOT NULL,"
            f" CONSTRAINT [PK_{s}_patient_measure] PRIMARY KEY ([Patient_ID], [Measure_Code])",
        ),
    ]


def ensure_schema(conn: Any, schema: str) -> None:
    statements = schema_statements(schema)  # checks the schema name before anything touches the connection
    cur = conn.cursor()
    for stmt in statements:
        cur.execute(stmt)
    conn.commit()


def drop_schema(conn: Any, schema: str) -> None:
    """Remove the scratch schema and everything in it. Refuses any schema that is not eric_*."""
    s = check_schema(schema)
    cur = conn.cursor()
    for table in reversed(TABLES):
        cur.execute(f"IF OBJECT_ID(N'[{s}].[{table}]', N'U') IS NOT NULL DROP TABLE [{s}].[{table}]")
    cur.execute(f"IF SCHEMA_ID(N'{s}') IS NOT NULL EXEC(N'DROP SCHEMA [{s}]')")
    conn.commit()


# ---------------------------------------------------------------- load
def merge_sql(schema: str) -> str:
    s = check_schema(schema)
    data = ", ".join(f"[{c}]" for c in COLUMNS)
    src_data = ", ".join(f"src.[{c}]" for c in COLUMNS)
    updates = ", ".join(f"t.[{c}] = src.[{c}]" for c in COLUMNS if c not in KEY_COLUMNS)
    return (
        "SET NOCOUNT ON; DECLARE @a TABLE (act NVARCHAR(10)); "
        f"MERGE [{s}].[patient_measure] AS t "
        f"USING (SELECT {data}, source_file FROM [{s}].[stg_patient_measure] WHERE source_file = ? AND run_id = ?) AS src "
        "ON t.[Patient_ID] = src.[Patient_ID] AND t.[Measure_Code] = src.[Measure_Code] "
        # an older As_Of_Date never overwrites a newer one (same rule as the SQLite upsert)
        f"WHEN MATCHED AND src.[As_Of_Date] >= t.[As_Of_Date] THEN UPDATE SET {updates}, "
        "t.source_file = src.source_file, t.loaded_at = ? "
        f"WHEN NOT MATCHED THEN INSERT ({data}, source_file, loaded_at) VALUES ({src_data}, src.source_file, ?) "
        "OUTPUT $action INTO @a; "
        "SELECT COALESCE(SUM(CASE WHEN act = 'INSERT' THEN 1 ELSE 0 END), 0), "
        "COALESCE(SUM(CASE WHEN act = 'UPDATE' THEN 1 ELSE 0 END), 0) FROM @a;"
    )


def dedupe(rows: Sequence[Tuple[str, ...]]) -> List[Tuple[str, ...]]:
    """One row per (Patient_ID, Measure_Code). A MERGE refuses duplicate source keys, so apply the SQLite rule first:
    a later line wins unless its As_Of_Date is older."""
    ki = [COLUMNS.index(c) for c in KEY_COLUMNS]
    ai = COLUMNS.index("As_Of_Date")
    best: Dict[Tuple[str, ...], Tuple[str, ...]] = {}
    for row in rows:
        key = tuple(row[i] for i in ki)
        if key not in best or row[ai] >= best[key][ai]:
            best[key] = row
    return list(best.values())


def to_db(row: Tuple[str, ...]) -> Tuple[Any, ...]:
    return tuple((int(v) if v != "" else None) if c in INTEGER_COLUMNS else v for c, v in zip(COLUMNS, row))


def _audit(cur: Any, schema: str, run_id: int, r: FileResult) -> None:
    cur.execute(
        f"INSERT INTO [{schema}].[etl_audit_log] (run_id, file_name, status, source_rows, bad_rows, rows_inserted,"
        " rows_updated, message, processed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            run_id,
            r.file_name,
            r.status,
            r.source_rows,
            r.bad_rows,
            r.rows_inserted,
            r.rows_updated,
            r.message[:4000],
            _now(),
        ),
    )


def _registry(cur: Any, schema: str, run_id: int, file_hash: str, r: FileResult) -> None:
    now = _now()
    cur.execute(
        f"UPDATE [{schema}].[etl_file_registry] SET status = ?, source_rows = ?, bad_rows = ?, run_id = ?, last_updated = ?"
        " WHERE file_hash = ?; IF @@ROWCOUNT = 0 "
        f"INSERT INTO [{schema}].[etl_file_registry] (file_hash, file_name, status, source_rows, bad_rows, run_id, last_updated)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            r.status,
            r.source_rows,
            r.bad_rows,
            run_id,
            now,
            file_hash,
            file_hash,
            r.file_name,
            r.status,
            r.source_rows,
            r.bad_rows,
            run_id,
            now,
        ),
    )


def _record_failure(
    conn: Any, schema: str, run_id: int, file_hash: str, r: FileResult, rejects: Sequence[Tuple[int, str]]
) -> None:
    cur = conn.cursor()
    if rejects:
        cur.executemany(
            f"INSERT INTO [{schema}].[etl_rejected_row] (run_id, file_name, line_no, reason) VALUES (?, ?, ?, ?)",
            [(run_id, r.file_name, ln, reason) for ln, reason in rejects],
        )
    _registry(cur, schema, run_id, file_hash, r)
    _audit(cur, schema, run_id, r)
    conn.commit()


def process_file(conn: Any, schema: str, run_id: int, path: Path, bad_row_threshold: float = 0.10) -> FileResult:
    s = check_schema(schema)
    name = path.name
    file_hash = _sha256(path)
    cur = conn.cursor()
    row = cur.execute(f"SELECT status FROM [{s}].[etl_file_registry] WHERE file_hash = ?", (file_hash,)).fetchone()
    conn.commit()
    if row and row[0] == "SUCCESS":
        return FileResult(name, "SKIPPED", message="identical content already loaded")

    parsed: ParsedFile = parse_file(path)
    result = FileResult(name, "FAILED", parsed.source_rows, len(parsed.rejects))
    if parsed.header_error:
        result.message = parsed.header_error
        _record_failure(conn, s, run_id, file_hash, result, [])
        return result
    ratio = (len(parsed.rejects) / parsed.source_rows) if parsed.source_rows else 0.0
    if ratio > bad_row_threshold:
        result.message = f"bad rows {len(parsed.rejects)}/{parsed.source_rows} exceed threshold {bad_row_threshold:.0%}; nothing loaded"
        _record_failure(conn, s, run_id, file_hash, result, parsed.rejects)
        return result

    rows = dedupe(parsed.good_rows)
    data = ", ".join(f"[{c}]" for c in COLUMNS)
    try:
        cur = conn.cursor()
        cur.fast_executemany = True
        if rows:
            marks = ", ".join("?" * (len(COLUMNS) + 3))
            cur.executemany(
                f"INSERT INTO [{s}].[stg_patient_measure] ({data}, source_file, run_id, loaded_at) VALUES ({marks})",
                [to_db(v) + (name, run_id, _now()) for v in rows],
            )
        now = _now()
        inserted, updated = cur.execute(merge_sql(s), (name, run_id, now, now)).fetchone()
        if parsed.rejects:
            cur.executemany(
                f"INSERT INTO [{s}].[etl_rejected_row] (run_id, file_name, line_no, reason) VALUES (?, ?, ?, ?)",
                [(run_id, name, ln, reason) for ln, reason in parsed.rejects],
            )
        result.status = "SUCCESS"
        result.rows_inserted, result.rows_updated = int(inserted), int(updated)
        _registry(cur, s, run_id, file_hash, result)
        _audit(cur, s, run_id, result)
        conn.commit()
    except _driver().Error as exc:
        conn.rollback()  # staging history, merge, registry and audit all undo together
        result.status = "FAILED"
        result.rows_inserted = result.rows_updated = 0
        result.message = f"database error: {type(exc).__name__}"
        _record_failure(conn, s, run_id, file_hash, result, parsed.rejects)
    return result


def run_pipeline_sqlserver(
    conn: Any, schema: str, source_dir: Path, bad_row_threshold: float = 0.10, only: Optional[Sequence[str]] = None
) -> RunSummary:
    """Load every .txt file under source_dir into the scratch schema. The caller owns (and closes) the connection."""
    s = check_schema(schema)
    files = discover(source_dir)
    if only is not None:
        files = [p for p in files if p.name in only]
    cur = conn.cursor()
    run_id = int(
        cur.execute(
            f"INSERT INTO [{s}].[etl_pipeline_run] (run_start, status) OUTPUT INSERTED.run_id VALUES (?, 'RUNNING')",
            (_now(),),
        ).fetchone()[0]
    )
    conn.commit()
    results: List[FileResult] = []
    for path in files:
        try:
            results.append(process_file(conn, s, run_id, path, bad_row_threshold))
        except Exception as exc:  # one bad file must not stop the run
            conn.rollback()
            results.append(FileResult(path.name, "FAILED", message=type(exc).__name__))
    ok = sum(r.status == "SUCCESS" for r in results)
    failed = sum(r.status == "FAILED" for r in results)
    skipped = sum(r.status == "SKIPPED" for r in results)
    status = "FAILED" if failed and not ok else "PARTIAL" if failed else "SUCCESS"
    conn.cursor().execute(
        f"UPDATE [{s}].[etl_pipeline_run] SET run_end = ?, status = ?, total_files = ?, success_count = ?, fail_count = ?,"
        " skip_count = ? WHERE run_id = ?",
        (_now(), status, len(results), ok, failed, skipped, run_id),
    )
    conn.commit()
    return RunSummary(run_id, status, results)
