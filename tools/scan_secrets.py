"""Scan files for things that must never be committed: secrets and SSN-like numbers.

Reports file:line and the kind of finding, never the matched value.

    python tools/scan_secrets.py            # scan the repo (CI, pre-commit)
    python tools/scan_secrets.py PATH ...   # scan specific files
    python tools/scan_secrets.py --hook     # Claude Code PostToolUse hook (JSON on stdin)

Exit codes: 0 clean, 1 findings (scan mode), 2 findings (hook mode, shown to Claude).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Iterable, List, Tuple

PATTERNS = [
    ("password assignment", re.compile(r"(?i)(password|passwd|pwd)\s*[:=]\s*['\"]?[^\s'\";{}]{4,}")),
    ("connection string with credentials", re.compile(r"(?i)\b(uid|user id)\s*=[^;]+;\s*(pwd|password)\s*=")),
    ("private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("Azure account key", re.compile(r"(?i)AccountKey=[A-Za-z0-9+/=]{20,}")),
    ("client secret", re.compile(r"(?i)client[_-]?secret\s*[:=]\s*['\"]?[^\s'\"]{8,}")),
    ("SSN-like number", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
]

SKIP_DIRS = {".git", "data", "logs", "__pycache__", ".venv", "venv", ".cowork-transfer", ".mypy_cache", ".ruff_cache"}
SKIP_SUFFIXES = {".db", ".sqlite", ".png", ".jpg", ".zip", ".pyc"}
SELF = Path(__file__).resolve()


def scan_file(path: Path) -> List[Tuple[int, str]]:
    if path.resolve() == SELF or path.suffix.lower() in SKIP_SUFFIXES:
        return []
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    hits = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for label, pattern in PATTERNS:
            if pattern.search(line):
                hits.append((line_no, label))
    return hits


def iter_repo_files(root: Path) -> Iterable[Path]:
    for path in root.rglob("*"):
        if path.is_file() and not any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            yield path


def report(paths: Iterable[Path]) -> int:
    count = 0
    for path in paths:
        for line_no, label in scan_file(path):
            count += 1
            print(f"{path}:{line_no}: possible {label} (value not shown)", file=sys.stderr)
    return count


def main(argv: List[str]) -> int:
    if argv[:1] == ["--hook"]:
        payload = json.load(sys.stdin)
        file_path = (payload.get("tool_input") or {}).get("file_path")
        if not file_path or not Path(file_path).is_file():
            return 0
        if report([Path(file_path)]):
            print(
                "STOP: protected information may have been written. Flag it to the human "
                "(type and location, never the value) and do not commit this file.",
                file=sys.stderr,
            )
            return 2
        return 0
    targets = [Path(a) for a in argv] if argv else list(iter_repo_files(Path.cwd()))
    found = report(targets)
    print(f"scan_secrets: {found} finding(s) in {len(targets)} file(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
