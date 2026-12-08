"""The Checker: read-only, deterministic. Compares one morning's file arrivals with the recent past.

Input is a list of Events (metadata only). Output is a Verdict: PASS, FAIL, ANOMALY or WAIT, plus the findings behind it.
It never changes anything and never calls a model. A language model may later write the words around a verdict; it can
not change the verdict.

Meaning of the four answers:
  PASS     every file Eric expects is in, and nothing looks wrong
  WAIT     nothing is wrong yet, but files are still due (before the cutoff)
  ANOMALY  files are in or on their way, but something is unusual (late, slow, much smaller or larger than usual)
  FAIL     something is wrong now: an empty file, an unfinished download, or files still missing at the cutoff

What Eric "expects" comes from history, not a fixed list: the tables that arrived on at least 60% of the last 7 normal
days. Weekly tables are therefore not waited for (the real gate treats them the same way: optional). A "normal" day is one with at least MIN_NORMAL_TABLES
tables. History is calendar days in MST. With fewer than MIN_HISTORY_DAYS normal days the Checker says ANOMALY (not
enough history) rather than guessing, but still reports empty and unfinished files as FAIL.
"""

from __future__ import annotations

from watch import calendar

import json
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

from watch.events import Event

PASS, FAIL, ANOMALY, WAIT = "PASS", "FAIL", "ANOMALY", "WAIT"

HISTORY_WINDOW_DAYS = 7
MIN_NORMAL_TABLES = 50
MIN_HISTORY_DAYS = 3
MIN_GAP_HISTORY = 3
CORE_SHARE = 0.6  # a table is "usual" if it arrived on at least this share of the history days
CUTOFF = time(8, 0)
EMPTY_GRACE_MINUTES = 30  # an empty file seen this recently may still be filling: ANOMALY, not FAIL, until it is redone or the time passes
COPY_GRACE_MINUTES = 5  # the audit polls about every 5 minutes, so a copy can end this long before its file time
SHORT_RATIO = 0.5  # file smaller than this share of the smallest recent copy of the same table
GROWTH_RATIO = 2.0  # file larger than this multiple of the largest recent copy of the same table
VOLATILE_RATIO = (
    4.0  # a table whose recent copies differ by more than this is not size-checked (its size means nothing)
)
PACE_GAP = 0.4  # arrived share this far below the usual share at the same time of day
LATE_MIN_MARGIN = timedelta(minutes=15)
MAX_NAMES = 12  # table names listed per finding

# Levels tuned on the 11/05 to 11/13 shadow days (docs/watch-layer.md, "Tuning"). A larger file was judged fine every time
# it was flagged and never caught a problem other rules missed, so it is a note. An empty file inside its grace time is
# "still due" (WAIT); it becomes EMPTY_FILE (FAIL) if not redone in time. A smaller file stays a warning (possible truncation).
GROWTH_LEVEL = "INFO"
EMPTY_RECENT_LEVEL = "INFO"

OK_STATUS = "DONE"


@dataclass(frozen=True)
class Finding:
    code: str
    level: str  # INFO, WARN, FAIL
    text: str
    tables: Tuple[str, ...] = ()


@dataclass
class Verdict:
    day: date
    as_of: time
    verdict: str
    expected: int
    arrived: int
    ready_at: Optional[time]
    history_days: int
    findings: List[Finding] = field(default_factory=list)

    def codes(self) -> List[str]:
        return [f.code for f in self.findings if f.level != "INFO"]


def group_by_day(events: Sequence[Event]) -> Dict[date, List[Event]]:
    out: Dict[date, List[Event]] = defaultdict(list)
    for e in events:
        out[e.ts.date()].append(e)
    for evs in out.values():
        evs.sort(key=lambda e: e.ts)
    return dict(out)


def _good(e: Event) -> bool:
    return e.status == OK_STATUS and (e.size_bytes or 0) > 0


def first_arrivals(events: Sequence[Event], upto: Optional[datetime] = None) -> Dict[str, Event]:
    """Earliest complete, non-empty copy of each table (optionally only those at or before `upto`)."""
    out: Dict[str, Event] = {}
    for e in sorted(events, key=lambda x: x.ts):
        if _good(e) and (upto is None or e.ts <= upto) and e.table not in out:
            out[e.table] = e
    return out


def normal_days(days: Dict[date, List[Event]], before: date) -> List[date]:
    """Most recent normal days before `before`, newest first, at most HISTORY_WINDOW_DAYS."""
    ok = [d for d in sorted(days, reverse=True) if d < before and len(first_arrivals(days[d])) >= MIN_NORMAL_TABLES]
    return ok[:HISTORY_WINDOW_DAYS]


def expected_tables(days: Dict[date, List[Event]], day: date, hist: Sequence[date]) -> Set[str]:
    if not hist:
        return set()
    seen: Dict[str, int] = defaultdict(int)
    for d in hist:
        for t in first_arrivals(days[d]):
            seen[t] += 1
    core = {t for t, n in seen.items() if n >= CORE_SHARE * len(hist)}
    return core


def _minutes(t: datetime) -> float:
    return t.hour * 60 + t.minute + t.second / 60.0


def _names(tables: Sequence[str]) -> str:
    shown = sorted(tables)[:MAX_NAMES]
    more = len(tables) - len(shown)
    return ", ".join(shown) + (f" and {more} more" if more > 0 else "")


def _same_daytype(d: date, other: date) -> bool:
    return calendar.is_weekend_like(d) == calendar.is_weekend_like(other)


def small_ok_for(day: date, regimes: Optional[Sequence[Regime]] = None) -> Set[str]:
    """Tables a recorded schedule says are small by design on `day` (see the small_ok field in regimes.json)."""
    regimes = load_regimes() if regimes is None else regimes
    out: Set[str] = set()
    for r in regimes:
        if r.covers(day):
            out.update(r.small_ok)
    return out


def empty_ok_for(day: date, regimes: Optional[Sequence[Regime]] = None) -> Set[str]:
    """Tables a recorded schedule says are empty by design on `day` (see the empty_ok field in regimes.json)."""
    regimes = load_regimes() if regimes is None else regimes
    out: Set[str] = set()
    for r in regimes:
        if r.covers(day):
            out.update(r.empty_ok)
    return out


def evaluate(
    days: Dict[date, List[Event]],
    day: date,
    as_of: time,
    cutoff: time = CUTOFF,
    waived: Optional[Sequence[str]] = None,
    small_ok: Optional[Sequence[str]] = None,
) -> Verdict:
    """Judge `day` using only events at or before `as_of` on that day, against earlier normal days.

    `waived` names tables a person has said are not due that day (a known schedule change, see watch/waivers.json).
    They are left out of the expected set and an INFO finding says so; nothing else about the day is relaxed.
    """
    upto = datetime.combine(day, as_of)
    todays = [e for e in days.get(day, []) if e.ts <= upto]
    hist = normal_days(days, day)
    expected = expected_tables(days, day, hist)
    skipped = sorted(expected & set(waived or ()))
    expected -= set(skipped)
    arrivals = first_arrivals(todays)
    findings: List[Finding] = []

    if len(hist) < MIN_HISTORY_DAYS:
        findings.append(Finding("HISTORY_SHORT", "WARN", f"only {len(hist)} normal earlier day(s) to compare with"))

    if skipped:
        findings.append(
            Finding(
                "WAIVED",
                "INFO",
                f"{len(skipped)} usual file(s) not due today by a recorded schedule change",
                tuple(skipped),
            )
        )

    if cutoff != CUTOFF:
        findings.append(
            Finding(
                "CUTOFF_MOVED", "INFO", f"cutoff is {cutoff:%H:%M} today by a recorded schedule (usual {CUTOFF:%H:%M})"
            )
        )

    # Empty files and unfinished downloads: deterministic, need no history.
    last_empty: Dict[str, datetime] = {}
    last_good: Dict[str, datetime] = {}
    for e in todays:
        if e.status == "EMPTY" or e.size_bytes == 0:
            last_empty[e.table] = max(e.ts, last_empty.get(e.table, e.ts))
        elif _good(e):
            last_good[e.table] = max(e.ts, last_good.get(e.table, e.ts))
    grace = timedelta(minutes=EMPTY_GRACE_MINUTES)
    refilled = sorted(t for t, ts in last_empty.items() if last_good.get(t, ts) > ts)
    empty_ok = set(empty_ok_for(day))  # recorded as empty by design: reported as INFO, never as a failure
    expected_empty = sorted(t for t in last_empty if t in empty_ok and t not in refilled)
    open_empty = sorted(t for t in last_empty if t not in refilled and t not in empty_ok)
    recent_empty = [t for t in open_empty if upto - last_empty[t] <= grace]
    empties = [t for t in open_empty if t not in recent_empty]
    for t in recent_empty:  # empty right now: still due, not arrived, even if a good copy came earlier
        arrivals.pop(t, None)
    if expected_empty:
        findings.append(
            Finding(
                "EXPECTED_EMPTY",
                "INFO",
                f"{len(expected_empty)} file(s) empty as recorded by design: {_names(expected_empty)}",
                tuple(expected_empty),
            )
        )
    if empties:
        findings.append(
            Finding("EMPTY_FILE", "FAIL", f"{len(empties)} file(s) empty: {_names(empties)}", tuple(empties))
        )
    if recent_empty:
        findings.append(
            Finding(
                "EMPTY_RECENT",
                EMPTY_RECENT_LEVEL,
                f"{len(recent_empty)} file(s) empty in the last {EMPTY_GRACE_MINUTES} minutes, may still be filling: {_names(recent_empty)}",
                tuple(recent_empty),
            )
        )
    if refilled:
        findings.append(
            Finding(
                "EMPTY_THEN_DONE", "INFO", f"{len(refilled)} file(s) were empty, then arrived complete", tuple(refilled)
            )
        )
    broken = []
    for t in sorted({e.table for e in todays if e.status == "INTERRUPTED"}):
        if t not in arrivals:
            broken.append(t)
    if broken:
        findings.append(
            Finding(
                "UNFINISHED_DOWNLOAD",
                "FAIL",
                f"{len(broken)} download(s) interrupted and not redone: {_names(broken)}",
                tuple(broken),
            )
        )
    redone = sorted({e.table for e in todays if e.status == "INTERRUPTED"} - set(broken))
    if redone:
        findings.append(
            Finding("INTERRUPTED_THEN_DONE", "INFO", f"{len(redone)} download(s) interrupted, then completed")
        )

    arrived_expected = expected & set(arrivals)
    missing = sorted(expected - set(arrivals))
    ready_at: Optional[time] = None
    if expected and not missing:
        ready_at = max(arrivals[t].ts for t in expected).time()

    if missing and as_of >= cutoff:
        findings.append(
            Finding(
                "MISSING_AT_CUTOFF",
                "FAIL",
                f"{len(missing)} usual file(s) not in by {cutoff:%H:%M}: {_names(missing)}",
                tuple(missing),
            )
        )

    # Pace: share of the usual set in, compared with the same time of day on earlier days. Under a recorded later cutoff the
    # day keeps a different clock, so it is compared only with days of the same kind (weekend with weekend).
    pace_hist = [d for d in hist if _same_daytype(d, day)] if cutoff != CUTOFF else list(hist)
    if missing and as_of < cutoff and len(pace_hist) >= MIN_GAP_HISTORY:
        shares = []
        for d in pace_hist:
            arr = first_arrivals(days[d], datetime.combine(d, as_of))
            shares.append(len(set(arr) & expected) / max(len(expected), 1))
        usual = statistics.median(shares)
        now = len(arrived_expected) / max(len(expected), 1)
        if usual - now >= PACE_GAP:
            findings.append(
                Finding(
                    "PACE_BEHIND",
                    "WARN",
                    f"{len(arrived_expected)} of {len(expected)} usual files in at {as_of:%H:%M}; usual share by now is {usual:.0%}",
                )
            )

    # Late completion against the same kind of day (weekday or weekend).
    if ready_at is not None:
        past = []
        for d in hist_all(days, day):
            if _same_daytype(d, day):
                full = first_arrivals(days[d])
                if expected <= set(full):
                    past.append(_minutes(max(full[t].ts for t in expected)))
        if len(past) >= MIN_HISTORY_DAYS:
            med = statistics.median(past)
            mad = statistics.median([abs(x - med) for x in past])
            limit = med + max(LATE_MIN_MARGIN.total_seconds() / 60.0, 1.5 * mad)
            now_min = ready_at.hour * 60 + ready_at.minute + ready_at.second / 60.0
            if now_min > limit:
                findings.append(
                    Finding(
                        "LATE_COMPLETE",
                        "WARN",
                        f"all usual files in at {ready_at:%H:%M}; usual is about {int(med) // 60:02d}:{int(med) % 60:02d}",
                    )
                )

    # File sizes against each table's usual size.
    short: List[str] = []
    expected_small: List[str] = []
    small = set(small_ok_for(day) if small_ok is None else small_ok)
    grown: List[str] = []
    unstable: List[str] = []
    for t, e in arrivals.items():
        past_sizes = [first_arrivals(days[d]).get(t) for d in hist]
        sizes = [x.size_bytes for x in past_sizes if x is not None and x.size_bytes]
        if len(sizes) >= MIN_HISTORY_DAYS and e.size_bytes:
            if max(sizes) > VOLATILE_RATIO * min(sizes):
                unstable.append(t)
            elif e.size_bytes < SHORT_RATIO * min(sizes):
                if t in small:
                    expected_small.append(t)
                else:
                    short.append(t)
            elif e.size_bytes > GROWTH_RATIO * max(sizes):
                grown.append(t)
    if unstable:
        findings.append(
            Finding(
                "SIZE_UNSTABLE",
                "INFO",
                f"{len(unstable)} file(s) not size-checked: recent copies differ by more than {VOLATILE_RATIO:.0f} times",
                tuple(sorted(unstable)),
            )
        )
    if short:
        findings.append(
            Finding(
                "SIZE_SHORT",
                "WARN",
                f"{len(short)} file(s) under half the smallest recent copy: {_names(short)}",
                tuple(sorted(short)),
            )
        )
    if expected_small:
        findings.append(
            Finding(
                "SIZE_SMALL_EXPECTED",
                "INFO",
                f"{len(expected_small)} file(s) small as recorded for this weekday: {_names(expected_small)}",
                tuple(sorted(expected_small)),
            )
        )
    if grown:
        findings.append(
            Finding(
                "SIZE_GROWTH",
                GROWTH_LEVEL,
                f"{len(grown)} file(s) over twice the largest recent copy: {_names(grown)}",
                tuple(sorted(grown)),
            )
        )

    if any(f.level == "FAIL" for f in findings):
        verdict = FAIL
    elif any(f.level == "WARN" for f in findings):
        verdict = ANOMALY
    elif missing:
        verdict = WAIT
    else:
        verdict = PASS
    return Verdict(day, as_of, verdict, len(expected), len(arrived_expected), ready_at, len(hist), findings)


def hist_all(days: Dict[date, List[Event]], before: date) -> List[date]:
    """All normal days before `before`, newest first (up to two weeks), for time-of-day comparisons."""
    ok = [d for d in sorted(days, reverse=True) if d < before and len(first_arrivals(days[d])) >= MIN_NORMAL_TABLES]
    return ok[: 2 * HISTORY_WINDOW_DAYS]


WAIVERS_FILE = Path(__file__).with_name("waivers.json")


def load_waivers(path: Path = WAIVERS_FILE) -> Dict[date, List[str]]:
    """Read watch/waivers.json: {"YYYY-MM-DD": {"tables": ["T1", ...], "note": "plain words"}}. A person writes this file.

    Missing file or empty means no waivers. A bad date or table list is an error, never silently ignored.
    """
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    out: Dict[date, List[str]] = {}
    for key, entry in raw.items():
        if key.startswith("_"):
            continue
        tables = entry.get("tables")
        if not isinstance(tables, list) or not all(isinstance(t, str) and t for t in tables):
            raise ValueError(f"waivers.json {key}: tables must be a list of table names")
        out[date.fromisoformat(key)] = list(tables)
    return out


REGIMES_FILE = Path(__file__).with_name("regimes.json")
_WEEKDAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


@dataclass(frozen=True)
class Regime:
    """A recorded schedule that holds over a date range: which usual files are not due, and when the cutoff is."""

    name: str
    start: date
    end: Optional[date]
    weekdays: Tuple[int, ...]  # empty = every day
    not_due: Tuple[str, ...]
    cutoff: Optional[time]
    note: str
    small_ok: Tuple[str, ...] = ()  # tables whose small size is expected on these days (reported as INFO)
    empty_ok: Tuple[str, ...] = ()  # tables whose empty file is expected on these days (reported as INFO, never FAIL)

    def covers(self, day: date) -> bool:
        if day < self.start or (self.end is not None and day > self.end):
            return False
        return not self.weekdays or day.weekday() in self.weekdays


def load_regimes(path: Path = REGIMES_FILE) -> List[Regime]:
    """Read watch/regimes.json: {"regimes": [{"name", "from", "to"?, "days"?, "not_due"?, "cutoff"?, "note"}]}.

    A person writes this file when a schedule changes for more than one day. Missing file means no regimes. Any bad entry is
    an error, never silently ignored. Two regimes that both set a cutoff for the same day are an error when that day is judged.
    """
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    out: List[Regime] = []
    for i, entry in enumerate(raw.get("regimes", [])):
        where = f"regimes.json entry {i + 1}"
        name, note = entry.get("name"), entry.get("note")
        if not isinstance(name, str) or not name or not isinstance(note, str) or not note:
            raise ValueError(f"{where}: name and note are required")
        start = date.fromisoformat(entry["from"])
        end = date.fromisoformat(entry["to"]) if entry.get("to") else None
        if end is not None and end < start:
            raise ValueError(f"{where}: 'to' is before 'from'")
        days = entry.get("days", [])
        if not isinstance(days, list) or any(d not in _WEEKDAYS for d in days):
            raise ValueError(f'{where}: days must be a list like ["sat", "sun"]')
        not_due = entry.get("not_due", [])
        if not isinstance(not_due, list) or not all(isinstance(t, str) and t for t in not_due):
            raise ValueError(f"{where}: not_due must be a list of table names")
        cutoff = None
        if entry.get("cutoff"):
            h, m = str(entry["cutoff"]).split(":")
            cutoff = time(int(h), int(m))
        small_ok = entry.get("small_ok", [])
        if not isinstance(small_ok, list) or not all(isinstance(t, str) and t for t in small_ok):
            raise ValueError(f"{where}: small_ok must be a list of table names")
        empty_ok = entry.get("empty_ok", [])
        if not isinstance(empty_ok, list) or not all(isinstance(t, str) and t for t in empty_ok):
            raise ValueError(f"{where}: empty_ok must be a list of table names")
        if not not_due and cutoff is None and not small_ok and not empty_ok:
            raise ValueError(f"{where}: sets no not_due, cutoff, small_ok or empty_ok, so it does nothing")
        out.append(
            Regime(
                name,
                start,
                end,
                tuple(_WEEKDAYS[d] for d in days),
                tuple(not_due),
                cutoff,
                note,
                tuple(small_ok),
                tuple(empty_ok),
            )
        )
    return out


def rules_for(
    day: date, waivers: Optional[Dict[date, List[str]]] = None, regimes: Optional[Sequence[Regime]] = None
) -> Tuple[List[str], time]:
    """What evaluate() needs for `day`: the waived tables (one-day waivers plus regimes) and the cutoff."""
    waivers = load_waivers() if waivers is None else waivers
    regimes = load_regimes() if regimes is None else regimes
    waived = set(waivers.get(day, []))
    cutoffs: Set[time] = set()
    for r in regimes:
        if r.covers(day):
            waived.update(r.not_due)
            if r.cutoff is not None:
                cutoffs.add(r.cutoff)
    if len(cutoffs) > 1:
        raise ValueError(f"regimes.json: more than one cutoff applies on {day}")
    return sorted(waived), (cutoffs.pop() if cutoffs else CUTOFF)
