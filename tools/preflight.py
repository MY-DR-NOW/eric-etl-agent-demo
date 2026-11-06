"""Pre-demo checklist: one command that says whether the demo machine is ready.

    python tools/preflight.py              # all checks, including the full test suite
    python tools/preflight.py --quick      # skip the test suite

Prints PASS / WARN / FAIL per check and exits 1 if anything FAILED. Reads only project files,
the approved-sources list and the synthetic_data folder; never the sandbox inbox.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from etl.guardrails import check_synthetic, load_manifest, sha256_file  # noqa: E402

Result = Tuple[str, str, str]  # (PASS|WARN|FAIL, check name, detail)


def check_python() -> Result:
    ok = sys.version_info >= (3, 8)
    return ("PASS" if ok else "FAIL", "Python 3.8+", sys.version.split()[0])


def check_manifest(manifest: Path, data_dirs: List[Path]) -> Result:
    entries = load_manifest(manifest)
    if not entries:
        return ("FAIL", "approved-sources list", f"{manifest} is missing or empty: Eric would refuse every file")
    permanent = [e for e in entries.values() if not str(e.get("note", "")).startswith("demo scenario")]
    if not permanent:
        return ("WARN", "approved-sources list", "only demo-scenario entries; no permanent approved file")
    on_disk = {}
    for d in data_dirs:
        if d.is_dir():
            for p in d.glob("*.txt"):
                on_disk[sha256_file(p)] = p
    problems = []
    for e in permanent:
        match = on_disk.get(e["sha256"])
        if match is None:
            problems.append(f"{e['name']}: approved but no matching file found (edited or moved?)")
        elif check_synthetic(match):
            problems.append(f"{match.name}: approved but no longer verifies as synthetic")
    if problems:
        return ("FAIL", "approved files verify", "; ".join(problems))
    return ("PASS", "approved files verify", f"{len(permanent)} approved file(s), all present and synthetic")


def check_manifest_review() -> Result:
    from tools.verify_manifest import verify

    problems = verify(ROOT / "approved_sources.json", [ROOT / "synthetic_data", ROOT / "tests" / "fixtures"])
    if problems:
        return ("FAIL", "approved list is sound", "; ".join(problems[:3]))
    return ("PASS", "approved list is sound", "every entry has a reviewable synthetic file, none temporary")


def check_unapproved_files(manifest: Path, data_dirs: List[Path]) -> Result:
    entries = load_manifest(manifest)
    stray = [p.name for d in data_dirs if d.is_dir() for p in d.glob("*.txt") if sha256_file(p) not in entries]
    if stray:
        return ("WARN", "data folders", f"not on the approved list (Eric would refuse): {', '.join(stray)}")
    return ("PASS", "data folders", "every .txt in the data folders is approved")


def check_agent_config() -> Result:
    settings = ROOT / ".claude" / "settings.json"
    agent = ROOT / ".claude" / "agents" / "eric.md"
    try:
        cfg = json.loads(settings.read_text(encoding="utf-8"))
        hook_cmds = json.dumps(cfg.get("hooks", {}).get("PreToolUse", []))
        agent_text = agent.read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        return ("FAIL", "agent config", f"cannot read settings or agent file: {type(exc).__name__}")
    tools_line = next((ln for ln in agent_text.splitlines() if ln.startswith("tools:")), "")
    problems = []
    if "phi_guard" not in hook_cmds:
        problems.append("PreToolUse phi_guard hook missing")
    if "phi_guard.py --strict" not in agent_text:
        problems.append("eric agent does not run the strict allow-list hook")
    if any(t in tools_line for t in ("Write", "Edit", "WebFetch", "WebSearch")):
        problems.append(f"eric agent has a write/web tool ({tools_line})")
    return (
        ("FAIL", "agent config", "; ".join(problems))
        if problems
        else ("PASS", "agent config", "guard hook on, strict hook on the Eric agent, no write or web tools")
    )


def check_no_env_files() -> Result:
    found = [p.name for p in ROOT.glob(".env*") if p.name != ".env.example"]
    return (
        ("FAIL", "no .env files", ", ".join(found))
        if found
        else ("PASS", "no .env files", "only .env.example (if any)")
    )


def check_claude_cli() -> Result:
    path = shutil.which("claude")
    if path:
        return ("PASS", "Claude Code CLI", "found, headless runner can be used")
    return (
        "WARN",
        "Claude Code CLI",
        "not on PATH: the live agent step needs the Claude Code app; tools/run_eric_agent.bat will not work",
    )


def check_windows_sandbox() -> Result:
    from tools.sandbox_vm import SANDBOX_EXE, sandbox_installed

    if sandbox_installed():
        return ("PASS", "Windows Sandbox", f"installed ({SANDBOX_EXE.name}): OS-level isolation available")
    return (
        "WARN",
        "Windows Sandbox",
        "not installed: only the in-process guard protects this machine; see docs/windows-sandbox.md to enable",
    )


def check_sandbox() -> Result:
    runs = ROOT / "sandbox" / "runs"
    cycles = len(list(runs.glob("cycle_*.json"))) + len(list(runs.glob("run_*.json"))) if runs.is_dir() else 0
    inbox = ROOT / "sandbox" / "inbox"
    n_inbox = len(list(inbox.iterdir())) if inbox.is_dir() else 0
    if cycles or n_inbox:
        return (
            "WARN",
            "sandbox state",
            f"{cycles} old run file(s), {n_inbox} inbox file(s): run tools/reset_sandbox.py --yes for a clean demo",
        )
    return ("PASS", "sandbox state", "clean")


def _run(cmd: List[str]) -> Tuple[int, str]:
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True)
    return proc.returncode, (proc.stdout + proc.stderr).strip().splitlines()[-1] if (
        proc.stdout + proc.stderr
    ).strip() else ""


def check_secret_scan() -> Result:
    code, last = _run([sys.executable, "tools/scan_secrets.py"])
    return ("PASS" if code == 0 else "FAIL", "secret scan", last)


def check_tests() -> Result:
    code, last = _run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."])
    return ("PASS" if code == 0 else "FAIL", "test suite", last)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="skip the test suite")
    args = ap.parse_args(argv)

    manifest = ROOT / "approved_sources.json"
    data_dirs = [ROOT / "synthetic_data", ROOT / "tests" / "fixtures"]
    checks: List[Callable[[], Result]] = [
        check_python,
        lambda: check_manifest(manifest, data_dirs),
        check_manifest_review,
        lambda: check_unapproved_files(manifest, data_dirs),
        check_agent_config,
        check_no_env_files,
        check_secret_scan,
        check_claude_cli,
        check_windows_sandbox,
        check_sandbox,
    ]
    if not args.quick:
        checks.append(check_tests)

    results = [c() for c in checks]
    width = max(len(r[1]) for r in results)
    for status, name, detail in results:
        print(f"{status:5} {name:<{width}}  {detail}")
    failed = sum(r[0] == "FAIL" for r in results)
    warned = sum(r[0] == "WARN" for r in results)
    print(f"\n{len(results) - failed - warned} passed, {warned} warning(s), {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
