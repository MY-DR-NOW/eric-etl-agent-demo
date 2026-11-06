"""Claude Code PreToolUse hook: keep every agent away from patient data.

Runs before EVERY tool call (Read, Grep, Glob, Bash, PowerShell, Edit, ...).
It blocks the call (exit 2, reason shown to Claude) if it touches a location
that holds or may hold PHI:

  - the inbox and working copies:   sandbox/inbox, sandbox/work
  - any database file:              *.db, *.sqlite, *.mdf, *.bak
  - network shares (UNC paths):     \\\\server\\share
  - database CLIs:                  sqlite3, sqlcmd, bcp, Invoke-Sqlcmd

The only allowed way to process data is the pipeline command itself, which
prints counts only:  python -m etl.eric  [--dry-run]

Safe for agents to read: sandbox/runs/*.json, sandbox/alerts/outbox/*.txt, sandbox/logs/*.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict

ALLOWED_COMMANDS = {
    "python -m etl.eric",
    "python -m etl.eric --dry-run",
}

BLOCKED = [
    ("the source inbox / working copies (may hold PHI)", re.compile(r"(?i)sandbox[\\/]+(inbox|work)\b")),
    ("a database file", re.compile(r"(?i)\.(db|sqlite3?|mdf|ldf|bak)\b")),
    ("a network share", re.compile(r"\\\\\\\\[A-Za-z0-9_.-]+\\\\")),
    ("a path that climbs out of its folder (..)", re.compile(r'(?:^|[\\/"\s])\.\.[\\/"]')),
    ("a database client", re.compile(r"(?i)\b(sqlite3|sqlcmd|bcp|invoke-sqlcmd)\b")),
]


ROOT = Path(__file__).resolve().parent.parent
# Strict (allow-list) mode: for headless Eric runs. Set ERIC_AGENT_STRICT=1 (tools/run_eric_agent.bat does).
STRICT_TOOLS = {"Read", "Glob", "Grep", "Bash", "PowerShell"}
STRICT_READ_DIRS = [ROOT / "sandbox" / "runs", ROOT / "sandbox" / "alerts" / "outbox", ROOT / "sandbox" / "logs"]


def _inside_allowed(raw: str) -> bool:
    if not raw or ".." in Path(raw).parts:
        return False
    p = Path(raw)
    p = (p if p.is_absolute() else ROOT / p).resolve()
    return any(p == d.resolve() or d.resolve() in p.parents for d in STRICT_READ_DIRS)


def check_strict(payload: Dict[str, Any]) -> str:
    """Allow-list for the Eric agent: one command, and read-only access to counts-only outputs. '' if allowed."""
    tool = payload.get("tool_name")
    tool_input = payload.get("tool_input") or {}
    if tool not in STRICT_TOOLS:
        return f"a tool ({tool}) that the Eric agent may not use"
    if tool in ("Bash", "PowerShell"):
        if str(tool_input.get("command", "")).strip() in ALLOWED_COMMANDS:
            return ""
        return "a command other than python -m etl.eric"
    where = str(tool_input.get("file_path") or tool_input.get("path") or "")
    if tool == "Glob" and not where:
        where = str(tool_input.get("pattern", "")).split("*")[0].rstrip("/\\")
    if _inside_allowed(where):
        return ""
    return "a location other than sandbox/runs, sandbox/alerts/outbox or sandbox/logs"


def check(payload: Dict[str, Any]) -> str:
    """Return a block reason, or '' if allowed."""
    if os.environ.get("ERIC_AGENT_STRICT") == "1":
        reason = check_strict(payload)
        if reason:
            return reason
    tool_input = payload.get("tool_input") or {}
    command = str(tool_input.get("command", "")).strip()
    if command in ALLOWED_COMMANDS:
        return ""
    if payload.get("tool_name") in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        # Writing code that mentions a .db path is fine; writing INTO a protected location is not.
        text = json.dumps(
            {"file_path": tool_input.get("file_path", ""), "notebook_path": tool_input.get("notebook_path", "")}
        )
    else:
        text = json.dumps(tool_input)
    for label, pattern in BLOCKED:
        if pattern.search(text):
            return label
    return ""


def main() -> int:
    payload = json.load(sys.stdin)
    reason = check(payload)
    if reason:
        print(
            f"BLOCKED by phi_guard: this {payload.get('tool_name', 'tool')} call touches {reason}. "
            "Agents never read patient data. Use `python -m etl.eric` and read sandbox/runs/latest.json "
            "(counts only). If you need row-level detail, ask the human to look.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
