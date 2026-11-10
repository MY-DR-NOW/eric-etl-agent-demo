"""Approval step for advise mode: a person answers each proposal with one short line, and the answer is logged.

Strict grammar, one reply per line or separated by semicolons:
    approve 3            reject 2            approve all            reject 4 wrong table
A line that does not match exactly is ignored and reported, never guessed at or partly followed. The optional note is
stored as text and is never read as an instruction. Advise mode: recording an approval changes nothing in any system. There
is no function here (or anywhere in `watch/`) that carries an action out.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Tuple

from watch import decisions

_LINE = re.compile(r"^(approve|reject)\s+(\d{1,4}|all)(?:\s+([A-Za-z0-9 ,.'\-]{1,100}))?$", re.I)
_APPROVER = re.compile(r"^[A-Za-z0-9_. \-]{1,40}$")
APPROVED, REJECTED = "approved", "rejected"


@dataclass
class ReplyResult:
    recorded: List[Tuple[int, str]] = field(default_factory=list)  # (proposal no, outcome)
    ignored: List[str] = field(default_factory=list)  # short reasons, never the text itself


def parse_replies(text: str) -> Tuple[List[Tuple[str, str, str]], int]:
    """(outcome, target, note) for each valid line, plus the number of lines that did not match."""
    out: List[Tuple[str, str, str]] = []
    bad = 0
    for part in re.split(r"[;\n]", text):
        part = part.strip()
        if not part:
            continue
        m = _LINE.match(part)
        if not m:
            bad += 1
            continue
        out.append(
            (APPROVED if m.group(1).lower() == "approve" else REJECTED, m.group(2).lower(), (m.group(3) or "").strip())
        )
    return out, bad


def apply_replies(
    conn: sqlite3.Connection, decision_ids: Dict[int, int], text: str, approver: str, now: datetime
) -> ReplyResult:
    """Log each valid reply. `decision_ids` maps proposal number to its decision-log id; unknown numbers are ignored."""
    result = ReplyResult()
    if not _APPROVER.match(approver):
        result.ignored.append("approver label not allowed")
        return result
    replies, bad = parse_replies(text)
    if bad:
        result.ignored.append(f"{bad} line(s) did not match the reply format")
    for outcome, target, note in replies:
        numbers = sorted(decision_ids) if target == "all" else ([int(target)] if int(target) in decision_ids else [])
        if not numbers:
            result.ignored.append("no such proposal number")
            continue
        for n in numbers:
            decisions.record_approval(conn, decision_ids[n], now, approver, outcome, note)
            result.recorded.append((n, outcome))
    return result
