"""Shadow mode (P4): Eric judges each real morning from a copy of the audit's event log, and is scored against what really happened.

Eric acts on nothing here. For one day it runs the Checker at fixed times, lets the Operator propose actions (logged, never
carried out) and lets the writers describe the result, then stores one record. A person later records the real outcome. The
scorecard compares the two.

Definitions (also printed on the scorecard page):
  alarm            Eric's verdict was FAIL or ANOMALY at any check time that day.
  hit              alarm, and a person says something really was wrong.
  false alarm      alarm, and a person says nothing was wrong.
  miss             no alarm, and a person says something really was wrong.
  quiet day        no alarm, and nothing was wrong.
  lead time        minutes from Eric's first flag to the first time a person or the audit noticed (positive = Eric was earlier).
  avoidable wait   minutes between Eric saying every usual file is in and the real first load, when both are known.
A day counts as complete only if the event copy covers every check time (plus the audit's polling gap).
"""

from __future__ import annotations

import hashlib
import json
import statistics
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from watch.checker import ANOMALY, COPY_GRACE_MINUTES, FAIL, Verdict, evaluate, group_by_day, rules_for
from watch.events import Event
from watch.loads import Load, add_to

DEFAULT_AS_OF = (time(7, 0), time(7, 20), time(8, 0), time(12, 0))
ALARM = (FAIL, ANOMALY)


@dataclass
class AsOfResult:
    as_of: str
    verdict: str
    arrived: int
    expected: int
    codes: List[str]
    ready_at: Optional[str]


@dataclass
class DayRecord:
    day: str
    run_utc: str
    events_copy: str
    events_sha256: str
    complete: bool
    unjudged: List[str]
    results: List[AsOfResult]
    first_flag: Optional[str]
    worst: str
    proposals: int
    reports: Dict[str, Dict[str, int]] = field(default_factory=dict)  # writer -> counts


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(str(path), "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def latest_copy(folder: Path, prefix: str = "events") -> Optional[Path]:
    """The newest dated copy (<prefix>_YYYYMMDD_HHMMSS.jsonl), or <prefix>.jsonl if that is all there is."""
    dated = sorted(folder.glob(prefix + "_*.jsonl"))
    if dated:
        return dated[-1]
    plain = folder / (prefix + ".jsonl")
    return plain if plain.exists() else None


_RANK = {"PASS": 0, "WAIT": 1, "ANOMALY": 2, "FAIL": 3}


def meta_path(copy: Path) -> Path:
    return copy.with_name(copy.stem + ".meta.json")


def observed_until(copy: Path) -> Optional[datetime]:
    """When the audit log was last seen, as recorded with the copy (MST). None if not recorded: then only events count."""
    m = meta_path(copy)
    if not m.exists():
        return None
    raw = json.loads(m.read_text(encoding="utf-8"))
    value = raw.get("observed_until")
    return datetime.fromisoformat(value) if isinstance(value, str) else None


def write_observed(copy: Path, when: datetime) -> None:
    meta_path(copy).write_text(
        json.dumps({"observed_until": when.replace(microsecond=0).isoformat()}, sort_keys=True), encoding="utf-8"
    )


def covered_until(events: Sequence[Event], seen: Optional[datetime]) -> Optional[datetime]:
    """How far the copy can be trusted: the later of its last event and the time the log was seen (silence then means nothing new)."""
    last = max((e.ts for e in events), default=None)
    if last is None:
        return None
    return max(last, seen) if seen is not None else last


def judge_day(
    events: Sequence[Event],
    day: date,
    as_of_times: Sequence[time],
    seen: Optional[datetime] = None,
    loads: Optional[Sequence[Load]] = None,
    loads_covered: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Run the Checker at each time the copy covers. Returns verdict objects, unjudged times and completeness."""
    data_end = covered_until(events, seen)
    days = group_by_day(events)
    verdicts: List[Verdict] = []
    unjudged: List[str] = []
    for t in as_of_times:
        moment = datetime.combine(day, t)
        if data_end is None or moment > data_end + timedelta(minutes=COPY_GRACE_MINUTES) or day not in days:
            unjudged.append(f"{t:%H:%M}")
            continue
        waived, cutoff = rules_for(day)
        v = evaluate(days, day, t, waived=waived, cutoff=cutoff)
        if loads is not None:
            v = add_to(v, days[day], loads, loads_covered)
        verdicts.append(v)
    return {"verdicts": verdicts, "unjudged": unjudged, "complete": not unjudged}


def make_record(
    day: date,
    verdicts: Sequence[Verdict],
    unjudged: Sequence[str],
    copy_name: str,
    copy_sha: str,
    run_utc: datetime,
    proposals: int,
    reports: Dict[str, Dict[str, int]],
) -> DayRecord:
    results = [
        AsOfResult(
            v.as_of.strftime("%H:%M"),
            v.verdict,
            v.arrived,
            v.expected,
            v.codes(),
            v.ready_at.strftime("%H:%M") if v.ready_at else None,
        )
        for v in verdicts
    ]
    flags = [r.as_of for r in results if r.verdict in ALARM]
    # An early WAIT that later became PASS is a normal morning, so "worst" is the highest alarm, else the last verdict.
    alarms = [r.verdict for r in results if r.verdict in ALARM]
    worst = max(alarms, key=lambda x: _RANK[x]) if alarms else (results[-1].verdict if results else "NONE")
    return DayRecord(
        day=day.isoformat(),
        run_utc=run_utc.strftime("%Y-%m-%d %H:%M:%S"),
        events_copy=copy_name,
        events_sha256=copy_sha,
        complete=not unjudged,
        unjudged=list(unjudged),
        results=results,
        first_flag=flags[0] if flags else None,
        worst=worst,
        proposals=proposals,
        reports=reports,
    )


def minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def classify(rec: Dict[str, Any], outcome: Optional[Dict[str, Any]]) -> str:
    if not rec["complete"]:
        return "incomplete"
    if outcome is None:
        return "no outcome yet"
    alarm = rec["worst"] in ALARM
    real = bool(outcome["real_problem"])
    if alarm and real:
        return "hit"
    if alarm:
        return "false alarm"
    return "miss" if real else "quiet day"


def day_row(
    rec: Dict[str, Any], outcome: Optional[Dict[str, Any]], deadman_problems: Sequence[str] = ()
) -> Dict[str, Any]:
    cls = classify(rec, outcome)
    lead: Optional[int] = None
    if outcome and rec["first_flag"] and outcome.get("first_notice"):
        lead = minutes(outcome["first_notice"]) - minutes(rec["first_flag"])
    ready = [r["ready_at"] for r in rec["results"] if r["ready_at"]]
    wait: Optional[int] = None
    if outcome and ready and outcome.get("real_first_load"):
        wait = minutes(outcome["real_first_load"]) - minutes(min(ready))
    weekday = date.fromisoformat(rec["day"]).weekday()
    return {
        "day": rec["day"],
        "weekend": weekday >= 5,
        "class": cls,
        "worst": rec["worst"],
        "first_flag": rec["first_flag"],
        "lead_minutes": lead,
        "avoidable_wait_minutes": wait,
        "touches": outcome["touches"] if outcome else None,
        "proposals": rec["proposals"],
        "reports": rec["reports"],
        "note": outcome["note"] if outcome else "",
        "deadman_problems": list(deadman_problems),
    }


def scorecard(
    records: Dict[str, Dict[str, Any]],
    outcomes: Dict[str, Dict[str, Any]],
    price_in: float = 0.0,
    price_out: float = 0.0,
    deadman: Optional[Mapping[str, Sequence[str]]] = None,
) -> Dict[str, Any]:
    """Totals and per-day rows. Prices are per million tokens and are inputs, never hard-coded."""
    deadman = deadman or {}
    rows = [day_row(records[d], outcomes.get(d), deadman.get(d, ())) for d in sorted(records)]
    counts: Dict[str, int] = defaultdict(int)
    for r in rows:
        counts[r["class"]] += 1
    leads = [r["lead_minutes"] for r in rows if r["lead_minutes"] is not None]
    waits = [r["avoidable_wait_minutes"] for r in rows if r["avoidable_wait_minutes"] is not None]
    weeks: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for r in rows:
        iso = date.fromisoformat(r["day"]).isocalendar()
        key = f"{iso[0]}-W{iso[1]:02d}"
        weeks[key]["days"] += 1
        weeks[key][r["class"]] += 1
        weeks[key]["touches"] += r["touches"] or 0
    writers: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for r in rows:
        for w, c in r["reports"].items():
            for k, v in c.items():
                writers[w][k] += v
    cost = {}
    for w, c in writers.items():
        usd = c["tokens_in"] * price_in / 1e6 + c["tokens_out"] * price_out / 1e6
        done = max(sum(1 for r in rows if w in r["reports"]), 1)
        cost[w] = {
            "reports": int(c["reports"]),
            "grader_pass_rate": (c["own_pass"] / c["reports"]) if c["reports"] else None,
            "tokens_in": int(c["tokens_in"]),
            "tokens_out": int(c["tokens_out"]),
            "cost_per_day": usd / done,
        }
    weekday_rows = [r for r in rows if not r["weekend"] and r["class"] in ("hit", "false alarm", "miss", "quiet day")]
    return {
        "days": len(rows),
        "counts": dict(counts),
        "false_alarms": counts["false alarm"],
        "misses": counts["miss"],
        "hits": counts["hit"],
        "weekday_false_alarms": sum(1 for r in weekday_rows if r["class"] == "false alarm"),
        "lead_minutes_median": statistics.median(leads) if leads else None,
        "lead_minutes_all": leads,
        "avoidable_wait_minutes_total": sum(waits) if waits else 0,
        "human_touches": sum(r["touches"] or 0 for r in rows),
        "deadman_gap_days": sum(1 for r in rows if r["deadman_problems"]),
        "proposals": sum(r["proposals"] for r in rows),
        "weeks": {k: dict(v) for k, v in sorted(weeks.items())},
        "writers": cost,
        "rows": rows,
    }


def asdict_record(rec: DayRecord) -> Dict[str, Any]:
    return asdict(rec)
