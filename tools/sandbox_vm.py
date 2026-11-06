"""Run Eric inside Windows Sandbox: an operating-system boundary, not just a Python one. Synthetic data only.

    python tools/sandbox_vm.py check-host                 # is Windows Sandbox installed? (read-only check)
    python tools/sandbox_vm.py prepare --mode verify      # build the private copy + eric_verify.wsb
    python tools/sandbox_vm.py prepare --mode cycle --inbox PATH
    python tools/sandbox_vm.py launch --mode verify       # start the VM (you double-click or run this)
    python tools/sandbox_vm.py check-results --mode verify
    python tools/sandbox_vm.py collect                    # copy counts-only results into sandbox/ for the agent

Why: the in-process guard is strong but it is still Python policing Python. Windows Sandbox is a disposable
Windows VM that Windows itself isolates: no network, no access to this machine's folders except the three that
are mounted, project and Python read-only, results the only writable mount, everything erased when it closes.

Modes:
  verify  run the isolation probes, the unit tests and the scripted demo inside the VM.
  cycle   run Eric once inside the VM on a read-only copy of an inbox; only counts-only files come back.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from etl.guardrails import ALLOWED_NAME, DEMO_MANIFEST_NAME, MAX_FILE_BYTES  # noqa: E402
from tools.windows_sandbox.vm_main import rmtree_force  # noqa: E402

VM_PROJECT = "C:\\ERIC\\project"
VM_PYTHON = "C:\\ERIC\\python"
VM_RESULTS = "C:\\ERIC\\results"
VM_INBOX = "C:\\ERIC\\inbox"
VM_WORK = "C:\\work"
COPY_IGNORE = shutil.ignore_patterns(
    "__pycache__", "*.pyc", ".mypy_cache", ".ruff_cache", ".git", "*.db", ".env*", "sandbox", "venv", "dist", "data"
)
RESULT_SUFFIXES = {".json", ".txt", ".log"}
SANDBOX_EXE = Path(os.environ.get("windir", "C:\\Windows")) / "System32" / "WindowsSandbox.exe"


def default_base() -> Path:
    root = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(root) / "ERIC_VM"


def is_unc(path: Path) -> bool:
    return str(path).startswith("\\\\")


def python_home() -> Path:
    """The real Python install (not the Microsoft Store stub) that gets mounted read-only into the VM."""
    home = Path(sys.base_prefix)
    if not (home / "python.exe").exists() or "WindowsApps" in str(home):
        raise SystemExit(f"cannot mount Python from {home}: need a normal python.org install (python.exe inside)")
    return home


def build_wsb(project: Path, python: Path, results: Path, inbox: Optional[Path], mode: str) -> str:
    """The Windows Sandbox configuration file (XML). Locked down: no network, no devices, three mounts."""
    cfg = ET.Element("Configuration")
    for tag, value in (
        ("VGpu", "Disable"),
        ("Networking", "Disable"),
        ("AudioInput", "Disable"),
        ("VideoInput", "Disable"),
        ("PrinterRedirection", "Disable"),
        ("ClipboardRedirection", "Disable"),
        ("ProtectedClient", "Enable"),
    ):
        ET.SubElement(cfg, tag).text = value
    ET.SubElement(cfg, "MemoryInMB").text = "4096"
    mapped = ET.SubElement(cfg, "MappedFolders")
    mounts: List[Tuple[Path, str, bool]] = [(project, VM_PROJECT, True), (python, VM_PYTHON, True)]
    if inbox is not None:
        mounts.append((inbox, VM_INBOX, True))
    mounts.append((results, VM_RESULTS, False))
    for host, inside, read_only in mounts:
        m = ET.SubElement(mapped, "MappedFolder")
        ET.SubElement(m, "HostFolder").text = str(host)
        ET.SubElement(m, "SandboxFolder").text = inside
        ET.SubElement(m, "ReadOnly").text = "true" if read_only else "false"
    args = f"--mode {mode} --project {VM_PROJECT} --results {VM_RESULTS} --work {VM_WORK}"
    if inbox is not None:
        args += f" --inbox {VM_INBOX}"
    logon = ET.SubElement(cfg, "LogonCommand")
    # No quotes needed: none of these paths contains a space.
    ET.SubElement(logon, "Command").text = (
        f"cmd /c {VM_PYTHON}\\python.exe -B {VM_PROJECT}\\tools\\windows_sandbox\\vm_main.py {args}"
        " & echo. & echo Eric sandbox run finished. You can close this window. & pause"
    )
    return ET.tostring(cfg, encoding="unicode")


def prepare(
    mode: str,
    base: Optional[Path] = None,
    inbox_src: Optional[Path] = None,
    with_demo_approvals: bool = False,
    python: Optional[Path] = None,
    project_root: Path = ROOT,
) -> Path:
    """Build the private copy of the project and the .wsb file. Returns the .wsb path."""
    base = base or default_base()
    if is_unc(base):  # test before resolve(): on other systems a share path would be rewritten into a local one
        raise SystemExit("the VM folder must be on a local disk (Windows Sandbox cannot mount shares)")
    base = base.resolve()
    if str(base).startswith(str(project_root.resolve())):
        raise SystemExit(
            "the VM folder must be on a local disk and outside the project (Windows Sandbox cannot mount shares)"
        )
    python = python or python_home()
    proj, results, inbox = base / "project", base / "results", base / "inbox"
    for d in (proj, results, inbox):
        if d.exists():
            rmtree_force(d)
    shutil.copytree(str(project_root), str(proj), ignore=COPY_IGNORE)
    demo = proj / DEMO_MANIFEST_NAME
    if demo.exists() and not with_demo_approvals:
        demo.unlink()
    elif with_demo_approvals and (project_root / DEMO_MANIFEST_NAME).exists():
        shutil.copyfile(str(project_root / DEMO_MANIFEST_NAME), str(demo))
    results.mkdir(parents=True)
    use_inbox: Optional[Path] = None
    if mode == "cycle":
        if inbox_src is None or not inbox_src.is_dir():
            raise SystemExit("cycle mode needs --inbox PATH (a folder of approved synthetic files)")
        inbox.mkdir(parents=True)
        for p in sorted(inbox_src.iterdir(), key=lambda q: q.name):
            if p.is_file() and not p.is_symlink() and ALLOWED_NAME.match(p.name) and p.stat().st_size <= MAX_FILE_BYTES:
                shutil.copyfile(str(p), str(inbox / p.name))
        use_inbox = inbox
    config: Dict[str, Any] = {
        "host_paths": [str(project_root), str(project_root.resolve()), str(Path.home()), str(inbox_src or "")],
        "host_user": Path.home().name,
        "read_only": [VM_PYTHON] + ([VM_INBOX] if use_inbox else []),
    }
    config["host_paths"] = [p for p in config["host_paths"] if p]
    (proj / "vm_config.json").write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    wsb = base / f"eric_{mode}.wsb"
    wsb.write_text(build_wsb(proj, python, results, use_inbox, mode), encoding="utf-8")
    return wsb


def sandbox_installed() -> bool:
    return SANDBOX_EXE.exists()


def check_results(results: Path, mode: str) -> Tuple[bool, List[str]]:
    lines: List[str] = []
    if mode == "verify":
        f = results / "verify.json"
        if not f.exists():
            return False, ["no verify.json yet: run the VM first (launch, wait for 'finished', then check again)"]
        rep = json.loads(f.read_text(encoding="utf-8"))
        for p in rep["isolation"]:
            lines.append(f"{'PASS' if p['ok'] else 'FAIL'}  {p['name']}: {p['observed']}")
        lines.append(f"{'PASS' if rep['tests_ok'] else 'FAIL'}  unit tests inside the VM: {rep['tests_tail']}")
        lines.append(f"{'PASS' if rep['demo_ok'] else 'FAIL'}  scripted demo inside the VM: {rep['demo_tail']}")
        return bool(rep["ok"]), lines
    f = results / "cycle_done.json"
    if not f.exists():
        return False, ["no cycle_done.json yet: run the VM first"]
    done = json.loads(f.read_text(encoding="utf-8"))
    lines.append(
        f"Eric exit code {done['eric_exit_code']}, {done['files_copied_in']} file(s) in, {done['result_files']} result file(s) out"
    )
    for n in done["files_skipped"]:
        lines.append(f"skipped (not an allowed file name): {n}")
    return True, lines


def collect(results: Path, project_root: Path = ROOT) -> int:
    """Copy counts-only results into the project's sandbox/ so the host agent can read them. Returns files copied."""
    copied = 0
    sb = project_root / "sandbox"
    for src_rel, dst_rel in (("runs", "runs"), ("alerts_outbox", "alerts/outbox"), ("logs", "logs")):
        src = results / src_rel
        if not src.is_dir():
            continue
        (sb / dst_rel).mkdir(parents=True, exist_ok=True)
        for f in src.iterdir():
            if f.is_file() and f.suffix.lower() in RESULT_SUFFIXES:
                shutil.copyfile(str(f), str(sb / dst_rel / f.name))
                copied += 1
    return copied


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=("check-host", "prepare", "launch", "check-results", "collect"))
    ap.add_argument("--mode", choices=("verify", "cycle"), default="verify")
    ap.add_argument("--inbox", type=Path)
    ap.add_argument("--base", type=Path)
    ap.add_argument("--with-demo-approvals", action="store_true")
    args = ap.parse_args(argv)
    base = (args.base or default_base()).resolve()
    if args.action == "check-host":
        if sandbox_installed():
            print(f"PASS  Windows Sandbox is installed ({SANDBOX_EXE})")
            return 0
        print("FAIL  Windows Sandbox is not installed. To enable it, open PowerShell AS ADMINISTRATOR and run:")
        print('      Enable-WindowsOptionalFeature -Online -FeatureName "Containers-DisposableClientVM" -All')
        print("      then restart the computer.")
        return 1
    if args.action == "prepare":
        wsb = prepare(args.mode, base, args.inbox, args.with_demo_approvals)
        print(
            f"prepared. Start it with:  python tools/sandbox_vm.py launch --mode {args.mode}\n  or double-click {wsb}"
        )
        return 0
    wsb = base / f"eric_{args.mode}.wsb"
    if args.action == "launch":
        if not sandbox_installed():
            print("Windows Sandbox is not installed: run  python tools/sandbox_vm.py check-host")
            return 1
        if not wsb.exists():
            print(f"nothing prepared yet: run  python tools/sandbox_vm.py prepare --mode {args.mode}")
            return 1
        subprocess.Popen([str(SANDBOX_EXE), str(wsb)])
        print("Windows Sandbox is starting. Wait for 'Eric sandbox run finished', then run check-results.")
        return 0
    if args.action == "check-results":
        ok, lines = check_results(base / "results", args.mode)
        print("\n".join(lines))
        print("\nRESULT: " + ("PASS" if ok else "FAIL"))
        return 0 if ok else 1
    print(f"copied {collect(base / 'results')} counts-only file(s) into sandbox/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
