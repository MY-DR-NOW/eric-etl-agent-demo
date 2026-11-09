"""Shadow mode on DEV: load the same approved synthetic files two ways and compare. Prints counts only, never a value.

    python tools/shadow_compare.py --server tcp:zz010psql000.database.windows.net,1433 --database DEV --reset

What it does:
  1. Takes the files in sandbox/inbox that pass Eric's file rules: allowed name, approved fingerprint, synthetic check.
     Anything else is refused and named, and nothing is loaded.
  2. Loads them with the SQLite pipeline (the demo's reference result) into a temporary folder.
  3. Loads the same files with the SQL Server pipeline into the scratch schema eric_shadow (any eric_* name is allowed, nothing else).
  4. Compares per-file status and counts, the number of rows, and every row. Output is counts and PASS/FAIL only.

This is a separate tool, not part of `python -m etl.eric`: Eric's process has no network by design, and that stays true.
It only ever writes to the scratch schema and the temporary folder. It never touches dbo, PROD or STG.
Exit code 0 = identical, 1 = a difference, 2 = refused or could not run.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from etl import sqlserver  # noqa: E402
from etl.guardrails import check_synthetic, load_approvals, select_inbox_files, sha256_file  # noqa: E402
from etl.pipeline import COLUMNS, KEY_COLUMNS, Config, RunSummary, run_pipeline  # noqa: E402

DEFAULT_SCHEMA = "eric_shadow"
KEY_IDX = [COLUMNS.index(c) for c in KEY_COLUMNS]
Row = Tuple[Optional[str], ...]


def gate_files(inbox: Path, approved: Dict[str, Dict[str, Any]]) -> Tuple[List[Path], List[Tuple[str, str]]]:
    """Same rules as Eric: name allow-list, approved fingerprint, synthetic check. Returns (accepted, [(name, reason)] refused)."""
    candidates, ignored = select_inbox_files(inbox)
    refused: List[Tuple[str, str]] = list(ignored)
    accepted: List[Path] = []
    for path in candidates:
        if sha256_file(path) not in approved:
            refused.append((path.name, "fingerprint is not in the approved-sources list"))
        elif check_synthetic(path):
            refused.append((path.name, "failed the synthetic-data check"))
        else:
            accepted.append(path)
    return accepted, refused


def _norm(v: Any) -> Optional[str]:
    return None if v is None else str(v)


def rows_by_key(rows: Sequence[Sequence[Any]]) -> Dict[Tuple[Optional[str], ...], Row]:
    out: Dict[Tuple[Optional[str], ...], Row] = {}
    for r in rows:
        norm = tuple(_norm(v) for v in r)
        out[tuple(norm[i] for i in KEY_IDX)] = norm
    return out


def compare_rows(a: Sequence[Sequence[Any]], b: Sequence[Sequence[Any]]) -> Dict[str, int]:
    """Counts of how two row sets differ. Keys are compared exactly (case-sensitive) on both sides."""
    ma, mb = rows_by_key(a), rows_by_key(b)
    return {
        "rows_sqlite": len(ma),
        "rows_sqlserver": len(mb),
        "only_in_sqlite": len(ma.keys() - mb.keys()),
        "only_in_sqlserver": len(mb.keys() - ma.keys()),
        "different_values": sum(1 for k in ma.keys() & mb.keys() if ma[k] != mb[k]),
    }


def compare_runs(a: RunSummary, b: RunSummary) -> Dict[str, Any]:
    fa = {r.file_name: r for r in a.results}
    fb = {r.file_name: r for r in b.results}
    fields = ("status", "source_rows", "bad_rows", "rows_inserted", "rows_updated")
    mismatched = sorted(
        n
        for n in fa.keys() | fb.keys()
        if n not in fa or n not in fb or any(getattr(fa[n], f) != getattr(fb[n], f) for f in fields)
    )
    return {
        "run_status_sqlite": a.status,
        "run_status_sqlserver": b.status,
        "files": len(fa),
        "files_that_differ": mismatched,
    }


def _sqlite_rows(db: Path) -> List[Tuple[Any, ...]]:
    cols = ", ".join(f"[{c}]" for c in COLUMNS)
    conn = sqlite3.connect(str(db))
    try:
        return [tuple(r) for r in conn.execute(f"SELECT {cols} FROM patient_measure")]
    finally:
        conn.close()


def _sqlserver_rows(conn: Any, schema: str) -> List[Tuple[Any, ...]]:
    s = sqlserver.check_schema(schema)
    cols = ", ".join(f"[{c}]" for c in COLUMNS)
    cur = conn.cursor()
    rows = [tuple(r) for r in cur.execute(f"SELECT {cols} FROM [{s}].[patient_measure]").fetchall()]
    conn.commit()
    return rows


def _schema_exists(conn: Any, schema: str) -> bool:
    n = conn.cursor().execute("SELECT COUNT(*) FROM sys.schemas WHERE name = ?", (schema,)).fetchone()[0]
    conn.commit()
    return bool(n)


def shadow_compare(conn: Any, schema: str, files: Sequence[Path], reset: bool = False) -> Dict[str, Any]:
    """Load `files` into SQLite (temp folder) and into the scratch schema, then compare. The caller owns the connection."""
    s = sqlserver.check_schema(schema)
    if _schema_exists(conn, s):
        if not reset:
            raise SystemExit(
                f"schema {s} already exists; run again with --reset to drop it first (it is a scratch schema)"
            )
        sqlserver.drop_schema(conn, s)
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "inbox"
        folder.mkdir()
        for p in files:
            shutil.copyfile(str(p), str(folder / p.name))
        ref = run_pipeline(Config(source_dir=folder, db_path=Path(tmp) / "ref.db"))
        sqlite_rows = _sqlite_rows(Path(tmp) / "ref.db")
    sqlserver.ensure_schema(conn, s)
    with tempfile.TemporaryDirectory() as tmp2:
        folder2 = Path(tmp2)
        for p in files:
            shutil.copyfile(str(p), str(folder2 / p.name))
        dev = sqlserver.run_pipeline_sqlserver(conn, s, folder2)
    report: Dict[str, Any] = {
        "schema": s,
        "runs": compare_runs(ref, dev),
        "rows": compare_rows(sqlite_rows, _sqlserver_rows(conn, s)),
    }
    r = report["rows"]
    report["identical"] = (
        not report["runs"]["files_that_differ"]
        and report["runs"]["run_status_sqlite"] == report["runs"]["run_status_sqlserver"]
        and r["only_in_sqlite"] == r["only_in_sqlserver"] == r["different_values"] == 0
    )
    return report


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--server", required=True)
    ap.add_argument("--database", required=True)
    ap.add_argument("--schema", default=DEFAULT_SCHEMA, help="scratch schema; must be eric_<name>")
    ap.add_argument("--sandbox", type=Path, default=ROOT / "sandbox")
    ap.add_argument("--reset", action="store_true", help="drop the scratch schema first if it already exists")
    ap.add_argument(
        "--keep", action="store_true", help="leave the scratch schema in place afterwards (default: drop it)"
    )
    args = ap.parse_args(argv)

    if "<" in args.server + args.database:
        print("Replace the placeholder with the real server and database name (no angle brackets).")
        return 2
    try:
        sqlserver.check_schema(args.schema)
    except ValueError as exc:
        print(f"refused: {exc}")
        return 2
    approved = load_approvals(ROOT / "approved_sources.json")
    files, refused = gate_files(args.sandbox / "inbox", approved)
    if refused or not files:
        for name, reason in refused:
            print(f"refused: {name}: {reason}")
        print("nothing was loaded" if refused else "no approved files in the inbox; nothing to compare")
        return 2

    conn = sqlserver.connect_interactive(args.server, args.database)
    try:
        report = shadow_compare(conn, args.schema, files, reset=args.reset)
        if not args.keep:
            sqlserver.drop_schema(conn, args.schema)
            report["schema_dropped"] = True
    finally:
        conn.close()
    print(json.dumps(report, indent=2))
    print("RESULT: " + ("IDENTICAL" if report["identical"] else "DIFFERENT"))
    return 0 if report["identical"] else 1


if __name__ == "__main__":
    sys.exit(main())
