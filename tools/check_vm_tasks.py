"""Check that the scheduled tasks Eric depends on still look the way they should. Run ON THE VM (read-only).

    python tools/check_vm_tasks.py                    # reads the live task list with PowerShell
    python tools/check_vm_tasks.py --snapshot f.json  # or a saved list (for tests)

Rules live in vm/expected_tasks.json: each named task must exist, must not be Disabled, and its arguments must not hold a forbidden
flag (for example --no-watch on the file audit task, which stopped the watcher on 11/20 to 11/24). The output names the task and the
flag only; arguments, paths and accounts are never printed. Exit code 1 when anything is off.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
EXPECTED = ROOT / "vm" / "expected_tasks.json"

_PS = (
    "Get-ScheduledTask | ForEach-Object { [pscustomobject]@{ name = $_.TaskName; state = [string]$_.State; "
    "arguments = ($_.Actions | ForEach-Object { $_.Arguments }) -join ' ' } } | ConvertTo-Json -Compress"
)


def compare(snapshot: List[Dict[str, Any]], expected: Dict[str, Any]) -> List[str]:
    """Plain problem lines, empty when every expected task is present, enabled and free of forbidden flags."""
    by_name = {str(t.get("name")): t for t in snapshot}
    problems: List[str] = []
    for rule in expected.get("tasks", []):
        name = str(rule["name"])
        task = by_name.get(name)
        if task is None:
            problems.append(f"{name}: task not found")
            continue
        if str(task.get("state", "")).lower() == "disabled":
            problems.append(f"{name}: task is Disabled")
        args = str(task.get("arguments") or "")
        for flag in rule.get("forbidden_args", []):
            if flag in args:
                problems.append(f"{name}: arguments contain {flag}")
        for need in rule.get("required_args", []):
            if need not in args:
                problems.append(f"{name}: arguments no longer contain {need}")
    return problems


def live_snapshot() -> Optional[List[Dict[str, Any]]]:
    """The task list from PowerShell, or None when it cannot be read."""
    try:
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS],
            capture_output=True,
            text=True,
            timeout=60,
        )
        data = json.loads(done.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if isinstance(data, dict):
        data = [data]  # ConvertTo-Json gives a bare object for one task
    return data if isinstance(data, list) else None


def task_problems(expected_path: Path = EXPECTED, snapshot: Optional[List[Dict[str, Any]]] = None) -> List[str]:
    """Problems against the expected file; a task list that cannot be read is itself a problem."""
    expected = json.loads(expected_path.read_text(encoding="utf-8"))
    snap = snapshot if snapshot is not None else live_snapshot()
    if snap is None:
        return ["the scheduled task list could not be read"]
    return compare(snap, expected)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--snapshot", type=Path)
    ap.add_argument("--expected", type=Path, default=EXPECTED)
    args = ap.parse_args(argv)
    snap = json.loads(args.snapshot.read_text(encoding="utf-8")) if args.snapshot else None
    problems = task_problems(args.expected, snap)
    for p in problems:
        print("PROBLEM " + p)
    if not problems:
        print("all expected tasks present, enabled and without forbidden flags")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
