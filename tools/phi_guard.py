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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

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


def _strings(value: Any) -> List[str]:
    """Every string anywhere inside a tool input (arguments can be nested)."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [t for v in value.values() for t in _strings(v)]
    if isinstance(value, (list, tuple)):
        return [t for v in value for t in _strings(v)]
    return []


def _inside_allowed(raw: str) -> bool:
    if not raw or ".." in re.split(r"[\\/]+", raw):
        return False
    try:
        p = Path(raw)
        p = (p if p.is_absolute() else ROOT / p).resolve()
        return any(p == d.resolve() or d.resolve() in p.parents for d in STRICT_READ_DIRS)
    except (OSError, ValueError, RuntimeError):
        return False  # a path the operating system cannot even resolve is never allowed


def check_strict(payload: Dict[str, Any]) -> str:
    """Allow-list for the Eric agent: one command, and read-only access to counts-only outputs. '' if allowed."""
    tool = payload.get("tool_name")
    tool_input = payload.get("tool_input") or {}
    if tool == "SubagentHandback":
        # How a sub-agent returns its written reply to the main session. It reads no file and runs no command.
        return ""
    if tool not in STRICT_TOOLS:
        return f"a tool ({tool}) that the Eric agent may not use"
    if any(".." in re.split(r"[\\/]+", t) for t in _strings(tool_input)):
        return "a path that climbs out of its folder (..)"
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


PROTECTED_FOR_EDITS = re.compile(r"(?i)(^|[\\/])approved_sources(\.demo)?\.json$")


def check(payload: Dict[str, Any], strict: bool = False) -> str:
    """Return a block reason, or '' if allowed. Any problem checking counts as a block (fail closed)."""
    try:
        return _check(payload, strict)
    except Exception:  # noqa: BLE001 - a guard that crashes must block, not wave the call through
        return "an input the guard could not check"


def _check(payload: Dict[str, Any], strict: bool) -> str:
    if not isinstance(payload, dict):
        return "an input the guard could not check"
    if strict or os.environ.get("ERIC_AGENT_STRICT") == "1":
        # An allow-list: what it permits needs no further checking, everything else is blocked.
        return check_strict(payload)
    tool_input = payload.get("tool_input") or {}
    if payload.get("tool_name") == "SubagentHandback":
        return ""  # a written reply: words like ".db" in it must not block it, and it reaches no file or command
    command = str(tool_input.get("command", "")).strip()
    if command in ALLOWED_COMMANDS:
        return ""
    if payload.get("tool_name") in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        target = str(tool_input.get("file_path", "") or tool_input.get("notebook_path", ""))
        if PROTECTED_FOR_EDITS.search(target.strip()):
            return "the approved-sources list (change it with tools/approve_source.py and a reviewed pull request)"
        # Writing code that mentions a .db path is fine; writing INTO a protected location is not.
        text = json.dumps({"file_path": target})
    else:
        text = json.dumps(tool_input)
    for label, pattern in BLOCKED:
        if pattern.search(text):
            return label
    return ""


DECISION_LOG = Path(os.environ.get("ERIC_GUARD_LOG") or ROOT / "sandbox" / "logs" / "guard_decisions.log")
DECISION_LOG_MAX_BYTES = 1_000_000


def log_decision(strict: bool, tool: str, reason: str) -> None:
    """Append one line per decision: time, mode, tool name, allowed or blocked, and the reason label.

    Never the command, path or any argument. This is the evidence that the hook ran, and in which mode, so a person can
    confirm that the Eric agent really is under the strict allow-list. Failure to log never changes the decision.
    """
    try:
        DECISION_LOG.parent.mkdir(parents=True, exist_ok=True)
        if DECISION_LOG.exists() and DECISION_LOG.stat().st_size > DECISION_LOG_MAX_BYTES:
            return
        mode = "strict" if strict else "normal"
        safe_tool = re.sub(r"[^A-Za-z0-9_.-]", "?", tool)[:40]
        safe_reason = re.sub(r"[^A-Za-z0-9 _.()/,-]", "?", reason)[:80]
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with DECISION_LOG.open("a", encoding="utf-8") as fh:
            fh.write(f"{stamp} mode={mode} tool={safe_tool} {'BLOCKED' if reason else 'allowed'} {safe_reason}\n")
    except Exception:  # noqa: BLE001 - logging must never change what the guard decides
        pass


def main(argv: Optional[List[str]] = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    strict = "--strict" in args
    try:
        payload = json.load(sys.stdin)
    except (ValueError, OSError):
        payload = None  # unreadable input: block, because exit code 1 would only warn and let the call run
    reason = check(payload, strict) if isinstance(payload, dict) else "an input the guard could not check"
    tool = str(payload.get("tool_name", "tool")) if isinstance(payload, dict) else "tool"
    log_decision(strict or os.environ.get("ERIC_AGENT_STRICT") == "1", tool, reason)
    if reason:
        print(
            f"BLOCKED by phi_guard: this {tool} call touches {reason}. "
            "Agents never read patient data. Use `python -m etl.eric` and read sandbox/runs/latest.json "
            "(counts only). If you need row-level detail, ask the human to look.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
