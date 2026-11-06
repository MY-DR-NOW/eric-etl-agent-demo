"""Runs INSIDE Windows Sandbox (a throw-away Windows VM with no network). Synthetic data only.

    python vm_main.py --mode verify --project C:\\ERIC\\project --results C:\\ERIC\\results --work C:\\work
    python vm_main.py --mode cycle  --project ... --inbox C:\\ERIC\\inbox --results ... --work ...

verify: prove the isolation from inside the VM (no network, read-only mounts, host files invisible), run the
        unit tests and the scripted demo on a private copy of the project, and write results/verify.json.
cycle:  copy the allowlisted files from the read-only inbox mount into a private sandbox, run Eric once,
        and hand back ONLY counts-only output (run summaries, alert text, log) in results/. Databases, work
        copies and inbox files never leave the VM.

The probes here use no audit hook: they test what the operating system itself enforces. This file also runs on
a normal machine (for the unit tests), where the isolation probes are expected to report that it is not isolated.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_HINT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_HINT))

from etl.guardrails import ALLOWED_NAME, MAX_FILE_BYTES, display_name  # noqa: E402

Probe = Dict[str, Any]
COPY_IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".mypy_cache", ".ruff_cache", ".git", "*.db", ".env*")
RESULT_SUFFIXES = {".json", ".txt", ".log"}  # the only kinds of file allowed to leave the VM


def _probe(name: str, expected: str, observed: str, ok: bool) -> Probe:
    return {"name": name, "expected": expected, "observed": observed, "ok": bool(ok)}


def _cannot_write(path: Path) -> Probe:
    target = path / "_isolation_probe.tmp"
    try:
        with open(str(target), "w") as fh:
            fh.write("x")
    except OSError as exc:
        return _probe(f"read-only mount: {path}", "write fails", f"write failed ({type(exc).__name__})", True)
    try:
        target.unlink()
    except OSError:  # pragma: no cover
        pass
    return _probe(f"read-only mount: {path}", "write fails", "write SUCCEEDED", False)


def isolation_probes(
    read_only: List[Path], host_paths: List[str], host_user: str, users_dir: Optional[Path] = None
) -> List[Probe]:
    """What the operating system, not Python, enforces. Every probe must report ok=True inside the VM."""
    probes: List[Probe] = []
    try:
        socket.create_connection(("1.1.1.1", 443), timeout=3).close()
        probes.append(_probe("no network (TCP)", "connection fails", "connected", False))
    except OSError as exc:
        probes.append(_probe("no network (TCP)", "connection fails", f"failed ({type(exc).__name__})", True))
    try:
        socket.getaddrinfo("example.com", 443)
        probes.append(_probe("no network (DNS)", "lookup fails", "resolved", False))
    except OSError as exc:
        probes.append(_probe("no network (DNS)", "lookup fails", f"failed ({type(exc).__name__})", True))
    probes += [_cannot_write(p) for p in read_only if p.exists()]
    visible = [p for p in host_paths if os.path.exists(p)]
    probes.append(
        _probe("host folders invisible", "none of the host paths exist", f"{len(visible)} visible", not visible)
    )
    drives = [c for c in "DEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(f"{c}:\\")]
    probes.append(_probe("no other drives (S:, D:, ...)", "only C:", ",".join(drives) or "only C:", not drives))
    users_dir = users_dir or Path(os.environ.get("SystemDrive", "C:") + "\\Users")
    users = sorted(p.name.lower() for p in users_dir.iterdir()) if users_dir.is_dir() else []
    probes.append(
        _probe(
            "host user profile absent",
            "no profile for the host user",
            "present" if host_user and host_user.lower() in users else "absent",
            not (host_user and host_user.lower() in users),
        )
    )
    stray: List[str] = []
    try:
        for pattern in ("fake_patient_records*", "PATIENT_MEASURE_*"):
            stray += [str(p) for p in users_dir.glob("*/**/" + pattern)][:3]
    except OSError:  # an unreadable folder holds nothing we could have put there
        pass
    probes.append(_probe("no data files in user profiles", "none", f"{len(stray)} found", not stray))
    return probes


def rmtree_force(path: Path) -> None:
    """Delete a folder even when copied read-only attributes (common on Windows) would stop shutil.rmtree."""

    def clear_and_retry(func: Any, target: str, _exc: Any) -> None:
        os.chmod(target, 0o700)
        func(target)

    shutil.rmtree(str(path), onerror=clear_and_retry)


def _copy_project(project: Path, work: Path) -> Path:
    dst = work / "project"
    if dst.exists():
        rmtree_force(dst)
    shutil.copytree(str(project), str(dst), ignore=COPY_IGNORE)
    return dst


def _last_lines(text: str, n: int = 3) -> str:
    return " | ".join(ln.strip() for ln in text.strip().splitlines()[-n:])


def run_verify(project: Path, results: Path, work: Path, config: Dict[str, Any]) -> Dict[str, Any]:
    results.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    ro = [project] + [Path(p) for p in config.get("read_only", [])]
    probes = isolation_probes(ro, config.get("host_paths", []), config.get("host_user", ""))
    copy = _copy_project(project, work)
    tests = subprocess.run(
        [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-t", "."],
        cwd=str(copy),
        capture_output=True,
        text=True,
    )
    demo = subprocess.run(
        [sys.executable, "-B", "tools/live_demo.py", "--fast"], cwd=str(copy), capture_output=True, text=True
    )
    report: Dict[str, Any] = {
        "isolation": probes,
        "isolation_ok": all(p["ok"] for p in probes),
        "tests_ok": tests.returncode == 0,
        "tests_tail": _last_lines(tests.stdout + tests.stderr),
        # names only (unittest prints "FAIL: test_x (module.Class)"), never output that could hold data
        "tests_failed": [
            ln.strip()[:200]
            for ln in (tests.stdout + tests.stderr).splitlines()
            if ln.startswith(("FAIL: ", "ERROR: ", "AssertionError"))
        ],
        "demo_ok": demo.returncode == 0,
        "demo_tail": _last_lines(demo.stdout + demo.stderr),
    }
    report["ok"] = bool(report["isolation_ok"] and report["tests_ok"] and report["demo_ok"])
    (results / "verify.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def run_cycle(project: Path, inbox: Path, results: Path, work: Path) -> Dict[str, Any]:
    """One Eric cycle on a private copy. Only counts-only files are handed back."""
    results.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    copy = _copy_project(project, work)
    inbox_dst = copy / "sandbox" / "inbox"
    inbox_dst.mkdir(parents=True, exist_ok=True)
    copied, skipped = 0, []
    for p in sorted(inbox.iterdir(), key=lambda q: q.name) if inbox.is_dir() else []:
        if p.is_file() and not p.is_symlink() and ALLOWED_NAME.match(p.name) and p.stat().st_size <= MAX_FILE_BYTES:
            shutil.copyfile(str(p), str(inbox_dst / p.name))
            copied += 1
        else:
            skipped.append(display_name(p.name))
    proc = subprocess.run(
        [sys.executable, "-B", "-m", "etl.eric", "--sandbox", str(copy / "sandbox")],
        cwd=str(copy),
        capture_output=True,
        text=True,
    )
    handed_back = 0
    for src_rel, dst_rel in (("runs", "runs"), ("alerts/outbox", "alerts_outbox"), ("logs", "logs")):
        src = copy / "sandbox" / src_rel
        if not src.is_dir():
            continue
        dst = results / dst_rel
        dst.mkdir(parents=True, exist_ok=True)
        for f in src.iterdir():
            if f.is_file() and f.suffix.lower() in RESULT_SUFFIXES:
                shutil.copyfile(str(f), str(dst / f.name))
                handed_back += 1
    done = {
        "mode": "cycle",
        "eric_exit_code": proc.returncode,
        "files_copied_in": copied,
        "files_skipped": skipped,
        "result_files": handed_back,
    }
    (results / "cycle_done.json").write_text(json.dumps(done, indent=2) + "\n", encoding="utf-8")
    return done


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("verify", "cycle"), required=True)
    ap.add_argument("--project", type=Path, required=True)
    ap.add_argument("--results", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--inbox", type=Path)
    args = ap.parse_args(argv)
    cfg_path = args.project / "vm_config.json"
    config: Dict[str, Any] = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.exists() else {}
    if args.mode == "verify":
        report = run_verify(args.project, args.results, args.work, config)
        print(json.dumps({k: report[k] for k in ("ok", "isolation_ok", "tests_ok", "demo_ok")}))
        return 0 if report["ok"] else 1
    if args.inbox is None:
        print("--inbox is required for cycle mode")
        return 2
    done = run_cycle(args.project, args.inbox, args.results, args.work)
    print(json.dumps(done))
    return 0


if __name__ == "__main__":
    sys.exit(main())
