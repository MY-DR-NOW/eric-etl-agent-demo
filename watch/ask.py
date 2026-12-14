"""Ask ERIC: plain questions answered from ERIC's own latest check, with the facts and their time shown. No model, read-only.

How it stays accurate:
  * The question is only ever matched against a fixed list of read tools. It is never run, never read as an instruction, and never
    put into a query. An unknown question gets the list of questions ERIC can answer.
  * Each tool reads only the latest check (latest.json), its history and the would-have-done log. It answers from what is there
    and says "not known" when it is not: ERIC never guesses and never fills a gap from memory.
  * Every answer carries its facts, its source and the time of the check it came from (MST).
  * A language model may later pick WHICH tool to run (`choose` is the only place for that); it can not add a tool and never writes
    a fact. Until a privacy review and a written approval say otherwise, no model is called.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from datetime import date

from watch import pipeline_map
from watch import ask_model
from watch import storage as storage_mod
from watch.actions import table_of_key

MAX_QUESTION = 200
QUESTIONS: Tuple[str, ...] = (
    "Is everything OK right now?",
    "Did the morning set load today?",
    "Did table MDN__DEMO_LIMIT load today?",
    "What do you know about table MDN__DepartmentDim?",
    "What would ERIC do about the open problems?",
    "How many days of storage space are left?",
    "When was the last check?",
)
_WORDS = {"OK": "OK", "WARN": "Look", "CRITICAL": "Act now", "UNKNOWN": "No data"}
_RANK = {"OK": 0, "UNKNOWN": 1, "WARN": 2, "CRITICAL": 3}


@dataclass
class Context:
    snap: Mapping[str, Any]
    status: Mapping[str, str]
    alerts: Sequence[Mapping[str, Any]]
    facts: Mapping[str, str]
    notes: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    proposals: Sequence[Mapping[str, Any]] = field(default_factory=list)
    eta: str = ""
    lookup: Optional[Callable[[str], Mapping[str, Any]]] = None  # table -> what people recorded (pipeline_map.info)
    storage: Optional[Mapping[str, Any]] = (
        None  # the storage monitor's latest daily summary (watch/storage.py), if connected
    )
    picker: Optional[Callable[[str], Optional[str]]] = (
        None  # optional model help (watch/ask_model.py); off unless all gates open
    )


@dataclass
class Answer:
    question: str
    tool: str
    known: bool
    text: str
    facts: List[str] = field(default_factory=list)
    source: str = ""
    as_of: str = ""


def clean(question: str) -> str:
    text = "".join(ch if ch.isprintable() else " " for ch in str(question))
    return " ".join(text.split())[:MAX_QUESTION]


def _hm(ts: Any) -> str:
    text = str(ts or "")
    return text[11:16] if len(text) >= 16 else "unknown time"


def _known_tables(ctx: Context) -> Dict[str, str]:
    names: Dict[str, str] = {}
    etl = ctx.snap.get("etl") or {}
    for rec in list(etl.get("loaded") or []) + list(etl.get("failed") or []):
        if isinstance(rec, dict) and rec.get("table"):
            names[str(rec["table"]).lower()] = str(rec["table"])
    for a in ctx.alerts:
        name = table_of_key(str(a.get("key", "")))
        if name:
            names.setdefault(name.lower(), name)
    return names


def _table_in(question: str, ctx: Context) -> Optional[str]:
    """A table name in the question: a known one, or anything that looks like one (MDN__...)."""
    known = _known_tables(ctx)
    for token in re.findall(r"[A-Za-z0-9_]{3,}", question):
        low = token.lower()
        if low in known:
            return known[low]
        for name_low, name in known.items():
            if name_low.replace("mdn__", "") == low:
                return name
    found = re.search(r"MDN__[A-Za-z0-9_]+", question, flags=re.I)
    return str(found.group(0)) if found else None


_PATTERNS: Tuple[Tuple[str, str], ...] = (
    ("storage", r"\b(storage|space|headroom|disk)\b"),
    ("would_do", r"\b(would|propose|proposal|reload|tracker|actions?)\b|do about"),
    ("morning", r"\b(morning|gate)\b|\b30\b"),
    ("last_check", r"last check|\b(fresh|updated)\b|when was"),
    ("state", r"\b(ok|wrong|problems?|alerts?|status|open|state|fine)\b|all good"),
)


def choose(question: str, ctx: Context) -> Tuple[str, Optional[str]]:
    """Pick one fixed tool by rules. A model (watch/ask_model.py, off by default) is asked only when this returns "unknown"."""
    q = question.lower()
    table = _table_in(question, ctx)
    if table:
        return (
            "table_info"
            if re.search(r"\b(know|about|owners?|owns|expected|empty|small|depends?|reports?|usual)\b", q)
            else "table"
        ), table
    for tool, pattern in _PATTERNS:
        if re.search(pattern, q):
            return tool, None
    return "unknown", None


def _worst(status: Mapping[str, str]) -> str:
    return max(status.values(), key=lambda s: _RANK.get(s, 1)) if status else "UNKNOWN"


def _state(ctx: Context) -> Tuple[str, List[str]]:
    worst = _worst(ctx.status)
    if not ctx.alerts:
        return f"Overall: {_WORDS.get(worst, worst)}. Nothing is open.", [
            f"{c}: {_WORDS.get(s, s)}" for c, s in ctx.status.items()
        ]
    lines = [f"{a.get('level')}: {a.get('title')}" for a in ctx.alerts]
    return f"Overall: {_WORDS.get(worst, worst)}. {len(ctx.alerts)} open.", lines


def _table(ctx: Context, table: str) -> Tuple[str, List[str], bool]:
    etl = ctx.snap.get("etl") or {}
    if etl.get("readable") is False:
        return f"ERIC cannot read the ETL log, so {table} is not known.", [], False
    low = table.lower()
    loaded = [r for r in etl.get("loaded") or [] if str(r.get("table", "")).lower() == low]
    failed = [r for r in etl.get("failed") or [] if str(r.get("table", "")).lower() == low]
    facts: List[str] = []
    for r in failed:
        facts.append(f"FAILED at {_hm(r.get('ts'))}" + (f", cause {r.get('cause')}" if r.get("cause") else ""))
    for r in loaded:
        facts.append(f"LOADED at {_hm(r.get('ts'))}: source {r.get('src')}, final {r.get('final')}, bad {r.get('bad')}")
    if loaded and failed:
        last_fail = max(str(r.get("ts")) for r in failed)
        if max(str(r.get("ts")) for r in loaded) > last_fail:
            return f"{table} failed earlier and was loaded again.", facts, True
    if failed:
        why = ""
        for a in ctx.alerts:
            if str(a.get("key", "")).startswith("LOAD_FAILED") and table_of_key(str(a.get("key", ""))) == table:
                why = str((ctx.notes.get(a["key"]) or {}).get("why") or "")
        return f"{table} failed and has not loaded since." + (f" Why: {why}" if why else ""), facts, True
    if loaded:
        return f"{table} loaded today.", facts, True
    return (
        f"No LOADED or FAILED line for {table} in the part of the ETL log ERIC reads (its latest 16 MB) so far today. That can mean it is not due yet.",
        facts,
        True,
    )


def answer(question: str, ctx: Context) -> Answer:
    """Answer from ERIC's own check. A model (when allowed) only names a tool for a question the rules did not understand."""
    q = clean(question)
    if choose(q, ctx)[0] == "unknown" and ctx.picker is not None:
        try:
            label = ctx.picker(q)
        except Exception:  # a model problem never breaks an answer
            label = None
        if label in ask_model.TOOLS:
            a = _answer(question, ctx, forced=label)
            a.source = (a.source + " (tool chosen by a model; the facts are ERIC's own)").strip()
            return a
    return _answer(question, ctx)


def _answer(question: str, ctx: Context, forced: Optional[str] = None) -> Answer:
    q = clean(question)
    as_of = str(ctx.snap.get("now") or "")
    stamp = f"{_hm(as_of.replace('T', ' '))} MST" if as_of else ""
    tool, table = choose(q, ctx) if forced is None else (forced, None)
    source = "ERIC's latest check"
    if tool == "state":
        text, facts = _state(ctx)
        return Answer(q, tool, True, text, facts, source, stamp)
    if tool == "table" and table:
        text, facts, known = _table(ctx, table)
        return Answer(q, tool, known, text, facts, source + ", the ETL load list", stamp)
    if tool == "table_info" and table:
        try:
            k = ctx.lookup(table) if ctx.lookup is not None else None
        except (OSError, ValueError):  # a bad map file: say not known, do not guess
            k = None
        facts = pipeline_map.describe(k) if k is not None else []
        recorded = bool(k and k.get("recorded"))
        text = (
            f"What people have recorded about {table}:"
            if recorded
            else f"Nothing is recorded about {table} in the pipeline map or the schedule regimes."
        )
        return Answer(
            q,
            tool,
            recorded,
            text,
            facts if recorded else [],
            "pipeline_map.json and regimes.json (written by people)",
            stamp,
        )
    if tool == "morning":
        gate = ctx.facts.get("GATE", "")
        text = f"Morning gate: {gate}." if gate else "The morning gate state is not known."
        facts = [f"Table loads: {ctx.facts.get('LOADS', 'not known')}"] + ([ctx.eta] if ctx.eta else [])
        return Answer(q, tool, bool(gate), text, facts, source + ", the gate state", stamp)
    if tool == "would_do":
        if not ctx.proposals:
            return Answer(
                q,
                tool,
                True,
                "Nothing to propose for the open items. ERIC drafts actions only for CRITICAL problems."
                if ctx.alerts
                else "Nothing is open, so there is nothing to propose.",
                [],
                "the would-have-done log",
                stamp,
            )
        facts = [
            f"{p.get('action')} {p.get('table') or ''}: {p.get('status')}".replace("  ", " ") for p in ctx.proposals
        ]
        return Answer(
            q,
            tool,
            True,
            "Demo mode: ERIC only says what it would do. Nothing is carried out.",
            facts,
            "the would-have-done log",
            stamp,
        )
    if tool == "last_check":
        return Answer(
            q,
            tool,
            bool(stamp),
            f"The last check was at {stamp or 'an unknown time'}. ERIC checks every 15 minutes.",
            [],
            source,
            stamp,
        )
    if tool == "storage":
        st = ctx.storage
        lines = storage_mod.headroom_lines(st) if st else []
        if not st or not lines:
            return Answer(
                q,
                tool,
                False,
                "Not known. ERIC has no storage monitor summary to read yet: the storage monitor's folder is not connected.",
                [],
                "none",
                stamp,
            )
        day = str(st.get("date", ""))
        text = f"Storage: {_WORDS.get(str(st.get('overall')), 'No data')} (storage monitor summary of {day})."
        try:
            age = (date.fromisoformat(as_of[:10]) - date.fromisoformat(day)).days
            if age >= 2:
                text += f" This summary is {age} days old."
        except ValueError:
            pass
        return Answer(q, tool, True, text, lines, f"storage monitor summary of {day}", day)
    return Answer(q, "unknown", False, "I can answer these questions:", list(QUESTIONS), "none", stamp)
