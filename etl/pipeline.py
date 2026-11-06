"""Synthetic patient-measure ETL: discover -> validate -> stage -> merge -> audit.

Standard library only (Python 3.8+). The demo target is SQLite. The table
shape mirrors the production MCF pipeline (staging table, curated upsert,
file registry, audit log, run record) so the load step can later be pointed
at SQL Server without changing the flow.

Logging rule: never log a field value from a source row. Log file names,
line numbers, counts and reasons only, so logs stay free of patient data.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

LOG = logging.getLogger("etl")

COLUMNS: Tuple[str, ...] = (
    "Patient_ID",
    "MRN",
    "First_Name",
    "Last_Name",
    "DOB",
    "Age",
    "Sex",
    "Payer",
    "Line_Of_Business",
    "Measure_Code",
    "Measure_Name",
    "Is_Eligible",
    "Epic_Status",
    "Payer_Status",
    "Is_Compliant",
    "Is_Open",
    "Last_Visit_Date",
    "Provider_ID",
    "Department_ID",
    "As_Of_Date",
)
KEY_COLUMNS: Tuple[str, ...] = ("Patient_ID", "Measure_Code")
DATE_COLUMNS: Tuple[str, ...] = ("DOB", "Last_Visit_Date", "As_Of_Date")
FLAG_COLUMNS: Tuple[str, ...] = ("Is_Eligible", "Is_Compliant", "Is_Open")
SEX_VALUES = frozenset({"M", "F", "U", "X"})
INTEGER_COLUMNS = frozenset({"Age", *FLAG_COLUMNS})

_STAGING_COLS = ",\n    ".join(f"{c} TEXT" for c in COLUMNS)
_CURATED_COLS = ",\n    ".join(
    f"{c} {'INTEGER' if c in INTEGER_COLUMNS else 'TEXT'}"
    f"{' NOT NULL' if c in KEY_COLUMNS or c == 'As_Of_Date' else ''}"
    for c in COLUMNS
)

SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS etl_pipeline_run (
    run_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    run_start     TEXT NOT NULL,
    run_end       TEXT,
    status        TEXT NOT NULL,
    total_files   INTEGER DEFAULT 0,
    success_count INTEGER DEFAULT 0,
    fail_count    INTEGER DEFAULT 0,
    skip_count    INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS etl_file_registry (
    file_hash    TEXT PRIMARY KEY,
    file_name    TEXT NOT NULL,
    status       TEXT NOT NULL,
    source_rows  INTEGER,
    bad_rows     INTEGER,
    run_id       INTEGER,
    last_updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS etl_audit_log (
    audit_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id        INTEGER NOT NULL,
    file_name     TEXT NOT NULL,
    status        TEXT NOT NULL,
    source_rows   INTEGER,
    bad_rows      INTEGER,
    rows_inserted INTEGER,
    rows_updated  INTEGER,
    message       TEXT,
    processed_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS etl_rejected_row (
    run_id    INTEGER NOT NULL,
    file_name TEXT NOT NULL,
    line_no   INTEGER NOT NULL,
    reason    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS stg_patient_measure (
    {_STAGING_COLS},
    source_file TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS patient_measure (
    {_CURATED_COLS},
    source_file TEXT NOT NULL,
    loaded_at   TEXT NOT NULL,
    PRIMARY KEY (Patient_ID, Measure_Code)
);
"""

# STG keeps an append-only history of every staged row (like the legacy STG
# database); PROD staging is transient and cleared after each merge.
STG_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS stg_patient_measure (
    {_STAGING_COLS},
    source_file TEXT NOT NULL,
    run_id      INTEGER NOT NULL,
    loaded_at   TEXT NOT NULL
);
"""

_DATA_COLS = ", ".join(COLUMNS)
_UPDATE_SET = ", ".join(f"{c} = excluded.{c}" for c in COLUMNS if c not in KEY_COLUMNS)

# Upsert = the SQL Server MERGE in the production pipeline. An older
# As_Of_Date never overwrites a newer one (stale-overwrite guard).
MERGE_SQL = f"""
INSERT INTO patient_measure ({_DATA_COLS}, source_file, loaded_at)
SELECT {_DATA_COLS}, source_file, ?
FROM stg_patient_measure
WHERE source_file = ?
ORDER BY rowid
ON CONFLICT (Patient_ID, Measure_Code) DO UPDATE SET
    {_UPDATE_SET},
    source_file = excluded.source_file,
    loaded_at = excluded.loaded_at
WHERE excluded.As_Of_Date >= patient_measure.As_Of_Date
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Config:
    source_dir: Path
    db_path: Path
    dry_run: bool = False
    bad_row_threshold: float = 0.10  # fraction of rows; above this the file fails
    stg_db_path: Optional[Path] = None  # STG database; None = PROD only

    @classmethod
    def from_env(cls) -> "Config":
        stg = os.environ.get("ETL_STG_DB_PATH")
        return cls(
            source_dir=Path(os.environ.get("ETL_SOURCE_DIR") or "data/inbox"),
            db_path=Path(os.environ.get("ETL_DB_PATH") or "data/etl_demo.db"),
            dry_run=(os.environ.get("ETL_DRY_RUN") or "").lower() in ("1", "true", "yes"),
            bad_row_threshold=float(os.environ.get("ETL_BAD_ROW_THRESHOLD") or 0.10),
            stg_db_path=Path(stg) if stg else None,
        )


@dataclass
class ParsedFile:
    good_rows: List[Tuple[str, ...]] = field(default_factory=list)
    rejects: List[Tuple[int, str]] = field(default_factory=list)
    source_rows: int = 0
    header_error: Optional[str] = None


@dataclass
class FileResult:
    file_name: str
    status: str  # SUCCESS | FAILED | SKIPPED | DRY_RUN
    source_rows: int = 0
    bad_rows: int = 0
    rows_inserted: int = 0
    rows_updated: int = 0
    message: str = ""


@dataclass
class RunSummary:
    run_id: Optional[int]
    status: str
    results: List[FileResult]

    @property
    def exit_code(self) -> int:
        return 1 if any(r.status == "FAILED" for r in self.results) else 0


# ---------------------------------------------------------------- validate
def _is_iso_date(value: str) -> bool:
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        return False
    return True


def validate_row(fields: Sequence[str]) -> Tuple[Optional[Tuple[str, ...]], Optional[str]]:
    """Return (clean_values, None) or (None, reason). Reasons name columns, never values."""
    if len(fields) != len(COLUMNS):
        return None, f"expected {len(COLUMNS)} fields, got {len(fields)}"
    values = tuple(f.strip() for f in fields)
    rec = dict(zip(COLUMNS, values))
    for col in KEY_COLUMNS + ("As_Of_Date",):
        if not rec[col]:
            return None, f"{col} is empty"
    for col in DATE_COLUMNS:
        if rec[col] and not _is_iso_date(rec[col]):
            return None, f"{col} is not a YYYY-MM-DD date"
    for col in FLAG_COLUMNS:
        if rec[col] not in ("0", "1"):
            return None, f"{col} must be 0 or 1"
    if rec["Age"] and (not rec["Age"].isdigit() or int(rec["Age"]) > 130):
        return None, "Age must be an integer 0-130"
    if rec["Sex"] and rec["Sex"] not in SEX_VALUES:
        return None, "Sex must be one of M, F, U, X"
    return values, None


def parse_file(path: Path) -> ParsedFile:
    """Read a pipe-delimited extract. Skips '#' comment lines and blank lines."""
    parsed = ParsedFile()
    header_seen = False
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as fh:
        for line_no, raw in enumerate(fh, start=1):
            line = raw.rstrip("\r\n").replace("\x00", "")
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            fields = line.split("|")
            if len(fields) == len(COLUMNS) + 1 and fields[-1] == "":
                fields = fields[:-1]  # Epic-style trailing delimiter
            if not header_seen:
                header_seen = True
                if [f.strip().lower() for f in fields] != [c.lower() for c in COLUMNS]:
                    parsed.header_error = "header does not match expected columns"
                    return parsed
                continue
            parsed.source_rows += 1
            values, reason = validate_row(fields)
            if values is None:
                parsed.rejects.append((line_no, reason or "invalid"))
            else:
                parsed.good_rows.append(values)
    if not header_seen:
        parsed.header_error = "file has no header row"
    return parsed


# ---------------------------------------------------------------- discover
def discover(source_dir: Path) -> List[Path]:
    if not source_dir.is_dir():
        raise FileNotFoundError(f"source folder not found: {source_dir}")
    files = sorted(p for p in source_dir.rglob("*.txt") if p.is_file())
    LOG.info("discovery: %d .txt file(s) under %s", len(files), source_dir)
    return files


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ---------------------------------------------------------------- load
def _record_failure(
    conn: sqlite3.Connection,
    run_id: int,
    file_hash: str,
    result: FileResult,
    rejects: Sequence[Tuple[int, str]],
) -> None:
    with conn:
        conn.executemany(
            "INSERT INTO etl_rejected_row (run_id, file_name, line_no, reason) VALUES (?, ?, ?, ?)",
            [(run_id, result.file_name, ln, reason) for ln, reason in rejects],
        )
        conn.execute(
            "INSERT INTO etl_file_registry"
            " (file_hash, file_name, status, source_rows, bad_rows, run_id, last_updated)"
            " VALUES (?, ?, 'FAILED', ?, ?, ?, ?)"
            " ON CONFLICT (file_hash) DO UPDATE SET status = 'FAILED',"
            " source_rows = excluded.source_rows, bad_rows = excluded.bad_rows,"
            " run_id = excluded.run_id, last_updated = excluded.last_updated",
            (file_hash, result.file_name, result.source_rows, result.bad_rows, run_id, _now()),
        )
        _audit(conn, run_id, result)


def _audit(conn: sqlite3.Connection, run_id: int, r: FileResult) -> None:
    conn.execute(
        "INSERT INTO etl_audit_log (run_id, file_name, status, source_rows, bad_rows,"
        " rows_inserted, rows_updated, message, processed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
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


def process_file(
    conn: sqlite3.Connection,
    cfg: Config,
    run_id: int,
    path: Path,
    stg_conn: Optional[sqlite3.Connection] = None,
) -> FileResult:
    name = path.name
    file_hash = _sha256(path)
    row = conn.execute("SELECT status FROM etl_file_registry WHERE file_hash = ?", (file_hash,)).fetchone()
    if row and row[0] == "SUCCESS":
        LOG.info("%s: skipped, identical content already loaded", name)
        return FileResult(name, "SKIPPED", message="identical content already loaded")

    parsed = parse_file(path)
    result = FileResult(name, "FAILED", parsed.source_rows, len(parsed.rejects))

    if parsed.header_error:
        result.message = parsed.header_error
        LOG.error("%s: %s", name, parsed.header_error)
        _record_failure(conn, run_id, file_hash, result, [])
        return result

    for line_no, reason in parsed.rejects:
        LOG.warning("%s: line %d rejected: %s", name, line_no, reason)

    bad_ratio = (len(parsed.rejects) / parsed.source_rows) if parsed.source_rows else 0.0
    if bad_ratio > cfg.bad_row_threshold:
        result.message = (
            f"bad rows {len(parsed.rejects)}/{parsed.source_rows} exceed threshold"
            f" {cfg.bad_row_threshold:.0%}; nothing loaded"
        )
        LOG.error("%s: %s", name, result.message)
        _record_failure(conn, run_id, file_hash, result, parsed.rejects)
        return result

    try:
        if stg_conn is not None:
            with stg_conn:
                stg_conn.executemany(
                    f"INSERT INTO stg_patient_measure ({_DATA_COLS}, source_file, run_id, loaded_at)"
                    f" VALUES ({', '.join('?' * (len(COLUMNS) + 3))})",
                    [values + (name, run_id, _now()) for values in parsed.good_rows],
                )
        with conn:  # one transaction per file: stage + merge + registry + audit
            conn.executemany(
                f"INSERT INTO stg_patient_measure ({_DATA_COLS}, source_file)"
                f" VALUES ({', '.join('?' * (len(COLUMNS) + 1))})",
                [values + (name,) for values in parsed.good_rows],
            )
            before = conn.execute("SELECT COUNT(*) FROM patient_measure").fetchone()[0]
            affected = conn.execute(MERGE_SQL, (_now(), name)).rowcount
            after = conn.execute("SELECT COUNT(*) FROM patient_measure").fetchone()[0]
            conn.execute("DELETE FROM stg_patient_measure WHERE source_file = ?", (name,))
            conn.executemany(
                "INSERT INTO etl_rejected_row (run_id, file_name, line_no, reason)" " VALUES (?, ?, ?, ?)",
                [(run_id, name, ln, reason) for ln, reason in parsed.rejects],
            )
            result.status = "SUCCESS"
            result.rows_inserted = after - before
            result.rows_updated = max(0, affected - result.rows_inserted)
            conn.execute(
                "INSERT INTO etl_file_registry"
                " (file_hash, file_name, status, source_rows, bad_rows, run_id, last_updated)"
                " VALUES (?, ?, 'SUCCESS', ?, ?, ?, ?)"
                " ON CONFLICT (file_hash) DO UPDATE SET status = 'SUCCESS',"
                " source_rows = excluded.source_rows, bad_rows = excluded.bad_rows,"
                " run_id = excluded.run_id, last_updated = excluded.last_updated",
                (file_hash, name, result.source_rows, result.bad_rows, run_id, _now()),
            )
            _audit(conn, run_id, result)
    except sqlite3.Error as exc:
        result.status = "FAILED"
        result.message = f"database error: {type(exc).__name__}: {exc}"
        LOG.error("%s: %s", name, result.message)
        if stg_conn is not None:
            # STG is written first and cannot share PROD's transaction. PROD rolled back, so take this
            # file's rows out of STG as well; otherwise the next attempt would stage the same rows twice.
            try:
                with stg_conn:
                    stg_conn.execute(
                        "DELETE FROM stg_patient_measure WHERE source_file = ? AND run_id = ?", (name, run_id)
                    )
            except sqlite3.Error:
                LOG.error("%s: could not remove the staged rows after the failure", name)
        _record_failure(conn, run_id, file_hash, result, parsed.rejects)
        return result

    LOG.info(
        "%s: loaded src=%d bad=%d inserted=%d updated=%d",
        name,
        result.source_rows,
        result.bad_rows,
        result.rows_inserted,
        result.rows_updated,
    )
    return result


# ---------------------------------------------------------------- orchestrate
def _dry_run(files: Sequence[Path]) -> RunSummary:
    results = []
    for path in files:
        parsed = parse_file(path)
        status = "FAILED" if parsed.header_error else "DRY_RUN"
        msg = parsed.header_error or f"would load {len(parsed.good_rows)} row(s)"
        LOG.info("DRY RUN %s: %s, %d rejected", path.name, msg, len(parsed.rejects))
        results.append(FileResult(path.name, status, parsed.source_rows, len(parsed.rejects), message=msg))
    return RunSummary(None, "DRY_RUN", results)


def run_pipeline(cfg: Config) -> RunSummary:
    files = discover(cfg.source_dir)
    if cfg.dry_run:
        return _dry_run(files)

    cfg.db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(cfg.db_path))
    stg_conn: Optional[sqlite3.Connection] = None
    try:
        conn.executescript(SCHEMA_SQL)
        if cfg.stg_db_path is not None:
            cfg.stg_db_path.parent.mkdir(parents=True, exist_ok=True)
            stg_conn = sqlite3.connect(str(cfg.stg_db_path))
            stg_conn.executescript(STG_SCHEMA_SQL)
        with conn:
            run_id = conn.execute(
                "INSERT INTO etl_pipeline_run (run_start, status) VALUES (?, 'RUNNING')",
                (_now(),),
            ).lastrowid
        assert run_id is not None

        results = []
        for path in files:
            try:
                results.append(process_file(conn, cfg, run_id, path, stg_conn))
            except Exception as exc:  # one bad file must not stop the run
                LOG.exception("%s: unexpected error", path.name)
                results.append(FileResult(path.name, "FAILED", message=type(exc).__name__))

        ok = sum(r.status == "SUCCESS" for r in results)
        failed = sum(r.status == "FAILED" for r in results)
        skipped = sum(r.status == "SKIPPED" for r in results)
        status = "FAILED" if failed and not ok else "PARTIAL" if failed else "SUCCESS"
        with conn:
            conn.execute(
                "UPDATE etl_pipeline_run SET run_end = ?, status = ?, total_files = ?,"
                " success_count = ?, fail_count = ?, skip_count = ? WHERE run_id = ?",
                (_now(), status, len(results), ok, failed, skipped, run_id),
            )
        LOG.info("run %d %s: %d ok, %d failed, %d skipped", run_id, status, ok, failed, skipped)
        return RunSummary(run_id, status, results)
    finally:
        conn.close()
        if stg_conn is not None:
            stg_conn.close()


def main(argv: Optional[Sequence[str]] = None) -> int:
    env = Config.from_env()
    ap = argparse.ArgumentParser(prog="python -m etl", description=__doc__.splitlines()[0])
    ap.add_argument("--source-dir", type=Path, default=env.source_dir)
    ap.add_argument("--db", type=Path, default=env.db_path)
    ap.add_argument("--dry-run", action="store_true", default=env.dry_run)
    ap.add_argument("--bad-row-threshold", type=float, default=env.bad_row_threshold)
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )
    cfg = Config(args.source_dir, args.db, args.dry_run, args.bad_row_threshold)
    try:
        summary = run_pipeline(cfg)
    except FileNotFoundError as exc:
        LOG.error("%s", exc)
        return 2
    # Unlike the legacy script (sys.exit(0) on fatal), failures return non-zero
    # so the scheduler / CD job can see them.
    return summary.exit_code


if __name__ == "__main__":
    sys.exit(main())
