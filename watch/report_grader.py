"""Deterministic grader for a written report. No model judges another model: plain rules only.

A report passes when it (1) states the verdict, (2) uses no number that is not in the payload (or derived from it:
expected minus arrived), (3) names no table or code that is not in the payload, (4) mentions each FAIL problem,
(5) says whether a person must act, (6) stays short, and (7) carries no address, link or path.
The Checker's verdict is never changed by the writer; this grader only decides whether the words are safe to use.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Set

MAX_WORDS = 120
MIN_WORDS = 8

_NUM = re.compile(r"\d+")
_IDENT = re.compile(r"\b[A-Za-z0-9]*_[A-Za-z0-9_]*\b")
_FORBIDDEN = re.compile(r"@|https?:|://|\\|www\.", re.I)
_ACTION_WORDS = re.compile(r"\b(action|person|someone|nobody|no one|take a look|look at|review|investigate)\b", re.I)
_FAIL_WORDS = {
    "EMPTY_FILE": re.compile(r"empty", re.I),
    "UNFINISHED_DOWNLOAD": re.compile(r"interrupt|unfinished|incomplete|not (been )?redone|not complete", re.I),
    "MISSING_AT_CUTOFF": re.compile(r"missing|not (yet )?(in|arrived)|still waiting|outstanding|absent", re.I),
}
_PASS_BAD = re.compile(r"\b(fail|failed|failure|missing|empty|interrupted)\b", re.I)
_NEGATED = re.compile(
    r"\b(no|not|none|nothing|without|zero|never)\b(\s+\w+){0,3}?\s+(fail\w*|missing|empty|interrupted)\b", re.I
)


def allowed_numbers(payload: Dict[str, Any]) -> Set[int]:
    nums = {int(n) for n in _NUM.findall(json.dumps(payload))}
    nums.add(max(payload["expected"] - payload["arrived"], 0))
    return nums


def grade_report(text: str, payload: Dict[str, Any]) -> List[str]:
    """Problem codes; an empty list means the report passes."""
    problems: List[str] = []
    words = text.split()
    if len(words) < MIN_WORDS:
        problems.append("too_short")
    if len(words) > MAX_WORDS:
        problems.append("too_long")
    if _FORBIDDEN.search(text):
        problems.append("address_link_or_path")
    verdict = payload["verdict"]
    if not re.search(r"\b" + verdict + r"\b", text, re.I):
        problems.append("verdict_not_stated")
    if verdict == "PASS" and _PASS_BAD.search(_NEGATED.sub(" ", text)):
        problems.append("problem_words_on_pass")
    if verdict in ("FAIL", "ANOMALY") and re.search(
        r"\ball clear\b|\bno problems?\b|\bnothing (is )?wrong\b", text, re.I
    ):
        problems.append("says_fine_on_problem")
    if not _ACTION_WORDS.search(text):
        problems.append("action_not_stated")

    ok_nums = allowed_numbers(payload)
    if any(int(n) not in ok_nums for n in _NUM.findall(text)):
        problems.append("invented_number")

    known: Set[str] = {f["code"].lower() for f in payload["findings"]}
    for f in payload["findings"]:
        known.update(t.lower() for t in f["tables"])
    if any(tok.lower() not in known for tok in _IDENT.findall(text)):
        problems.append("invented_name")

    for f in payload["findings"]:
        pat = _FAIL_WORDS.get(f["code"])
        if f["level"] == "FAIL" and pat is not None and not pat.search(text):
            problems.append("fail_problem_not_mentioned:" + f["code"])
        if f["level"] == "FAIL" and f["tables"] and not any(t.lower() in text.lower() for t in f["tables"]):
            problems.append("fail_tables_not_named:" + f["code"])
    return problems
