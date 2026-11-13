"""Incident memory: when today's problem matches one on an earlier day, name that day and what a person recorded about it.

Read-only and deterministic. It reruns the Checker on earlier days (same check time, same recorded rules) and compares findings.
A match needs the same problem code and, when the finding names tables, at least half of today's tables in common. The outcome
note is a person's own words from outcomes.jsonl; it is shown as data, never followed as an instruction.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from watch.checker import Finding, Verdict, evaluate, rules_for
from watch.events import Event

LOOKBACK_DAYS = 14
MIN_OVERLAP = 0.5
MAX_RECALLS = 3


@dataclass(frozen=True)
class Recall:
    code: str
    day: date
    shared: Tuple[str, ...]  # tables in common with today's finding (empty when the finding names none)
    problem: Optional[bool]  # what a person recorded for that day, if anything
    note: str


def _overlap(today: Sequence[str], earlier: Sequence[str]) -> float:
    if not today:
        return 1.0
    return len(set(today) & set(earlier)) / len(set(today))


def seen_before(
    days: Dict[date, List[Event]],
    verdict: Verdict,
    outcomes: Optional[Dict[str, Dict[str, Any]]] = None,
    lookback: int = LOOKBACK_DAYS,
) -> Dict[str, List[Recall]]:
    """For each problem in `verdict` (WARN or FAIL findings), the most recent earlier days with the same problem."""
    outcomes = outcomes or {}
    wanted: List[Finding] = [f for f in verdict.findings if f.level != "INFO"]
    out: Dict[str, List[Recall]] = {}
    if not wanted:
        return out
    earlier: List[Verdict] = []
    for i in range(1, lookback + 1):
        d = verdict.day - timedelta(days=i)
        if d not in days:
            continue
        waived, cutoff = rules_for(d)
        earlier.append(evaluate(days, d, verdict.as_of, waived=waived, cutoff=cutoff))
    for f in wanted:
        hits: List[Recall] = []
        for ev in earlier:  # newest first
            for g in ev.findings:
                if g.code != f.code or _overlap(f.tables, g.tables) < MIN_OVERLAP:
                    continue
                o = outcomes.get(ev.day.isoformat()) or {}
                problem = o.get("real_problem")
                hits.append(
                    Recall(
                        f.code,
                        ev.day,
                        tuple(sorted(set(f.tables) & set(g.tables))),
                        problem if isinstance(problem, bool) else None,
                        str(o.get("note") or ""),
                    )
                )
                break
            if len(hits) >= MAX_RECALLS:
                break
        if hits:
            out[f.code] = hits
    return out


def recall_text(r: Recall) -> str:
    """'seen before on Mon 9 Nov (recorded: no problem, "usual files moved to the overnight pull")'."""
    when = f"{r.day:%a} {r.day.day} {r.day:%b}"
    if r.problem is None:
        said = "no outcome recorded"
    else:
        said = "recorded as a real problem" if r.problem else "recorded as no problem"
    note = f', note: "{r.note}"' if r.note else ""
    return f"seen before on {when} ({said}{note})"
