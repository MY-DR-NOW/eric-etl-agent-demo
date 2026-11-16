"""Eric's morning cycle.

    look for files -> alert "received" -> copy to work -> preprocess/validate
    -> load STG + PROD (merge) -> clean up work copies -> alert "complete"

    python -m etl.eric             # real cycle against ./sandbox
    python -m etl.eric --dry-run   # look and validate only, no writes to databases

Prints a JSON run summary (counts, statuses, line numbers, column names, and
no field values) and writes it to sandbox/runs/. That summary is the only
output the eric Claude agent reads. The agent never opens source files or
databases.

Sandbox layout (gitignored):
    sandbox/inbox/          files arrive here (never modified by the pipeline)
    sandbox/work/raw/       transient working copies, deleted after each run
    sandbox/stg.db          STG database (append-only staging history)
    sandbox/prod.db         PROD database (curated table + registry + audit)
    sandbox/alerts/outbox/  one .txt per alert
    sandbox/runs/           run summaries (latest.json + run_<id>.json)
    sandbox/logs/           eric.log
"""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from etl.alerts import send_alert
from etl.guardrails import (
    access_report,
    check_synthetic,
    display_name,
    install_runtime_guard,
    load_approvals,
    select_inbox_files,
)
from etl.oslimits import apply_job_limits
from etl.pipeline import Config, RunSummary, _dry_run, _now, _sha256, run_pipeline
from etl.runlock import acquire as acquire_lock
from etl.runlock import release as release_lock

LOG = logging.getLogger("etl.eric")
MAX_REJECTS_REPORTED = 20


class Sandbox:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.inbox = root / "inbox"
        self.work = root / "work" / "raw"
        self.stg_db = root / "stg.db"
        self.prod_db = root / "prod.db"
        self.outbox = root / "alerts" / "outbox"
        self.runs = root / "runs"
        self.logs = root / "logs"

    def ensure(self) -> None:
        for d in (self.inbox, self.work, self.outbox, self.runs, self.logs):
            d.mkdir(parents=True, exist_ok=True)


def _loaded_hashes(prod_db: Path) -> Set[str]:
    if not prod_db.exists():
        return set()
    with closing(sqlite3.connect(str(prod_db))) as conn, conn:
        try:
            rows = conn.execute("SELECT file_hash FROM etl_file_registry WHERE status = 'SUCCESS'").fetchall()
        except sqlite3.OperationalError:
            return set()
    return {r[0] for r in rows}


def _rejects(prod_db: Path, run_id: int) -> List[Dict[str, Any]]:
    with closing(sqlite3.connect(str(prod_db))) as conn, conn:
        rows = conn.execute(
            "SELECT file_name, line_no, reason FROM etl_rejected_row WHERE run_id = ? ORDER BY file_name, line_no",
            (run_id,),
        ).fetchall()
    return [{"file_name": f, "line_no": ln, "reason": r} for f, ln, r in rows]


def _write_summary(sb: Sandbox, summary: Dict[str, Any]) -> None:
    text = json.dumps(summary, indent=2)
    (sb.runs / "latest.json").write_text(text, encoding="utf-8")
    if summary.get("run_id") is not None:
        (sb.runs / f"run_{summary['run_id']}.json").write_text(text, encoding="utf-8")
    # One file per cycle (NO_FILES days included) so the console can show history.
    # The Windows clock can tick in steps of about 16 ms, so two quick cycles may get the same time stamp: never overwrite.
    stem = f"cycle_{datetime.now().strftime('%Y%m%dT%H%M%S%f')}"
    path = sb.runs / f"{stem}.json"
    n = 1
    while path.exists():
        path = sb.runs / f"{stem}_{n}.json"
        n += 1
    path.write_text(text, encoding="utf-8")


def run_cycle(
    root: Path,
    dry_run: bool = False,
    bad_row_threshold: float = 0.10,
    approved: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Tuple[Dict[str, Any], int]:
    """One morning cycle. `approved` = approved-sources list {sha256: entry}; None means not enforced (library use),
    an empty dict means nothing is approved. The command line always enforces it."""
    sb = Sandbox(root)
    sb.ensure()
    started = _now()
    summary: Dict[str, Any] = {"run_id": None, "started_at": started, "dry_run": dry_run, "alerts": []}

    # 1. Look for files. Only allowlisted names are considered; everything else is reported by name and never opened.
    inbox_files, ignored = select_inbox_files(sb.inbox)
    loaded = _loaded_hashes(sb.prod_db)
    candidates = [p for p in inbox_files if _sha256(p) not in loaded]

    # 1b. Synthetic-data gate: one row that does not look synthetic refuses the whole file.
    refused: List[Dict[str, Any]] = [
        {"file_name": display_name(n), "reasons": [{"line_no": 0, "column": "-", "reason": why}]} for n, why in ignored
    ]
    new_files: List[Path] = []
    for p in candidates:
        if approved is not None and _sha256(p) not in approved:
            refused.append(
                {
                    "file_name": p.name,
                    "reasons": [
                        {"line_no": 0, "column": "-", "reason": "file fingerprint is not on the approved-sources list"}
                    ],
                }
            )
            continue
        violations = check_synthetic(p)
        if violations:
            refused.append(
                {
                    "file_name": p.name,
                    "reasons": [{"line_no": ln, "column": col, "reason": why} for ln, col, why in violations],
                }
            )
        else:
            new_files.append(p)
    summary["files_received"] = len(new_files)
    summary["files_refused"] = len(refused)
    summary["refused"] = refused
    for r in refused:
        alert = send_alert(
            sb.outbox,
            "FILE_REFUSED",
            f"ERIC ETL - file REFUSED (not verified as synthetic): {r['file_name']}",
            {
                "status": "REFUSED",
                "file_name": r["file_name"],
                "message": "nothing was copied or loaded; a person must review this file",
                "rejects": [
                    f"line {x['line_no']} column {x['column']}: {x['reason']}"
                    for x in r["reasons"][:MAX_REJECTS_REPORTED]
                ],
            },
        )
        summary["alerts"].append(alert.name)

    if not new_files:
        status = "REFUSED" if refused else "NO_FILES"
        summary.update(status=status, finished_at=_now(), files=[], rejects=[])
        if not refused:
            alert = send_alert(
                sb.outbox,
                "NO_FILES",
                "ERIC ETL - no new files received this morning",
                {
                    "status": "NO_FILES",
                    "files_received": 0,
                    "message": f"{len(inbox_files)} file(s) in inbox, all already loaded",
                },
            )
            summary["alerts"].append(alert.name)
        summary["exit_code"] = 1 if refused else 0
        _write_summary(sb, summary)
        return summary, summary["exit_code"]

    # 2. Alert: file received.
    for p in new_files:
        stat = p.stat()
        alert = send_alert(
            sb.outbox,
            "FILE_RECEIVED",
            f"ERIC ETL - file received: {p.name}",
            {
                "file_name": p.name,
                "file_size_kb": round(stat.st_size / 1024, 1),
                "received_at": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
            },
        )
        summary["alerts"].append(alert.name)

    # 3-5. Preprocess + load. Source files in the inbox are never touched; we work on copies.
    if dry_run:
        result: RunSummary = _dry_run(new_files)
    else:
        copies: List[Path] = []
        try:
            for p in new_files:
                dst = sb.work / p.name
                shutil.copy2(str(p), str(dst))
                if dst.stat().st_size != p.stat().st_size:
                    raise IOError(f"copy size mismatch for {p.name}")
                copies.append(dst)
            result = run_pipeline(
                Config(
                    source_dir=sb.work,
                    db_path=sb.prod_db,
                    bad_row_threshold=bad_row_threshold,
                    stg_db_path=sb.stg_db,
                )
            )
        finally:
            for c in copies:
                c.unlink()

    files = [
        {
            "file_name": r.file_name,
            "status": r.status,
            "source_rows": r.source_rows,
            "bad_rows": r.bad_rows,
            "rows_inserted": r.rows_inserted,
            "rows_updated": r.rows_updated,
            "message": r.message,
        }
        for r in result.results
    ]
    rejects = _rejects(sb.prod_db, result.run_id) if result.run_id is not None else []
    summary.update(
        run_id=result.run_id,
        status=result.status,
        finished_at=_now(),
        files_loaded=sum(f["status"] == "SUCCESS" for f in files),
        files_failed=sum(f["status"] == "FAILED" for f in files),
        files_skipped=sum(f["status"] == "SKIPPED" for f in files),
        files=files,
        rejects=rejects[:MAX_REJECTS_REPORTED],
        rejects_total=len(rejects),
    )

    # 6. Alert: complete.
    alert = send_alert(
        sb.outbox,
        "RUN_COMPLETE" if result.exit_code == 0 else "RUN_FAILED",
        f"ERIC ETL - run {result.run_id} {result.status}",
        {
            "run_id": result.run_id,
            "status": result.status,
            "files_received": len(new_files),
            "files_loaded": summary["files_loaded"],
            "files_failed": summary["files_failed"],
            "files": [
                f"{f['file_name']}: {f['status']} src={f['source_rows']} bad={f['bad_rows']}"
                f" inserted={f['rows_inserted']} updated={f['rows_updated']} {f['message']}".rstrip()
                for f in files
            ],
            "rejects": [f"{r['file_name']} line {r['line_no']}: {r['reason']}" for r in summary["rejects"]],
        },
    )
    summary["alerts"].append(alert.name)
    exit_code = result.exit_code
    if refused:  # valid files were loaded, but something was refused: still needs a person
        exit_code = 1
        if summary["status"] == "SUCCESS":
            summary["status"] = "PARTIAL"
    summary["exit_code"] = exit_code
    _write_summary(sb, summary)
    return summary, exit_code


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m etl.eric", description="Eric's morning ETL cycle (sandbox).")
    ap.add_argument("--sandbox", type=Path, default=Path("sandbox"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument(
        "--approved-manifest",
        type=Path,
        default=None,
        help="approved-sources list (default: approved_sources.json next to the sandbox folder, i.e. the project root)",
    )
    ap.add_argument("--bad-row-threshold", type=float, default=0.10)
    args = ap.parse_args(argv)

    manifest_path = args.approved_manifest or (args.sandbox.resolve().parent / "approved_sources.json")
    approved = load_approvals(manifest_path)  # read before the runtime guard closes the door on other folders
    Sandbox(args.sandbox).ensure()
    lock = args.sandbox / "eric.lock"
    if not acquire_lock(lock):  # before the runtime guard, like every other read of the outside world
        print(json.dumps({"status": "LOCKED", "message": "another Eric cycle is running; nothing was done"}))
        return 4
    try:
        return _run(args, approved)
    finally:
        release_lock(lock)


def _run(args: argparse.Namespace, approved: Optional[Dict[str, Dict[str, Any]]]) -> int:
    root = Path(__file__).resolve().parent.parent
    job_limits = apply_job_limits()  # Windows enforces: no child processes, capped memory (before ctypes is blocked)
    install_runtime_guard([root / "etl", root / "tools"], args.sandbox, LOG)  # cannot be undone in this process
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[logging.StreamHandler(sys.stderr), logging.FileHandler(str(args.sandbox / "logs" / "eric.log"))],
    )
    LOG.info("operating-system job limits applied: %s", job_limits)
    try:
        summary, code = run_cycle(args.sandbox, args.dry_run, args.bad_row_threshold, approved)
    except Exception as exc:  # last-resort alert; type name only, never data
        LOG.exception("cycle crashed")
        send_alert(
            args.sandbox / "alerts" / "outbox",
            "RUN_CRASHED",
            "ERIC ETL - cycle crashed",
            {"status": "CRASHED", "message": type(exc).__name__},
        )
        print(json.dumps({"status": "CRASHED", "error_type": type(exc).__name__}))
        return 3
    report = access_report()
    report["os_job_limits"] = job_limits
    (args.sandbox / "runs" / "access_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
