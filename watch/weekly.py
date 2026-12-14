"""The weekly scorecard text: what ERIC saw this week, in plain words. Pure: it reads rows it is given and sends nothing.

Counts, times, table names and fixed words only. Nothing here reads a file, a database or the network.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Mapping, Sequence, Tuple

from watch.runbook import normal_key, open_days

_RANK = {"OK": 0, "UNKNOWN": 1, "WARN": 2, "CRITICAL": 3}
_WORDS = {"OK": "OK", "UNKNOWN": "no data", "WARN": "look", "CRITICAL": "act now"}


def week_days(today: date) -> List[str]:
    return [(today - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]


def _family(key: str) -> str:
    return normal_key(key)


def build(
    history: Sequence[Mapping[str, Any]],
    today: date,
    outcomes_by_day: Mapping[str, Mapping[str, Any]],
    missing_outcomes: Iterable[str],
    would_have_done: Sequence[Mapping[str, Any]],
) -> Tuple[str, str]:
    days = week_days(today)
    rows = [r for r in history if str(r.get("now", ""))[:10] in days]
    worst: Dict[str, str] = {}
    for r in rows:
        d = str(r["now"])[:10]
        w = str(r.get("worst", "UNKNOWN"))
        if d not in worst or _RANK.get(w, 1) > _RANK.get(worst[d], 1):
            worst[d] = w
    raised: Dict[str, set] = {}  # type: ignore[type-arg]
    for r in rows:
        for k in r.get("new") or []:
            raised.setdefault(_family(str(k)), set()).add(str(r["now"])[:10])
    mails = sum(1 for r in rows if str(r.get("mail", "")).startswith("sent"))
    last_alerts = [str(k) for k in (rows[-1].get("alerts") or [])] if rows else []
    lines = [f"ERIC weekly scorecard: {days[0]} to {days[-1]}", ""]
    lines.append(f"Checks run: {len(rows)}. Days with checks: {len(worst)} of 7. Mails sent: {mails}.")
    lines.append(
        "Worst state per day: "
        + ", ".join(f"{d[5:]} {_WORDS.get(worst.get(d, 'UNKNOWN'), 'no data')}" for d in days)
        + "."
    )
    if raised:
        lines += ["", "Problems raised this week (days seen):"]
        for fam, ds in sorted(raised.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:8]:
            lines.append(f"  - {fam}: {len(ds)} day(s)")
    else:
        lines += ["", "No problem was raised this week."]
    if last_alerts:
        lines += ["", "Still open at the last check:"]
        for k in last_alerts[:8]:
            n, since = open_days(k, history, today.isoformat())
            lines.append(f"  - {k.split(':')[0]}: open {n} day(s) in a row (since {since[5:]})")
    week_out = [d for d in days if d in outcomes_by_day]
    problems = sum(1 for d in week_out if outcomes_by_day[d].get("real_problem"))
    lines += ["", f"Outcomes recorded this week: {len(week_out)} of 7 ({problems} problem day(s))."]
    miss = sorted(set(missing_outcomes))
    if miss:
        lines.append("Days still without an outcome: " + ", ".join(m[5:] for m in miss[:10]) + ".")
    wdd = [r for r in would_have_done if str(r.get("date", "")) in days]
    certain = sum(1 for r in wdd if r.get("certain") and r.get("action") == "RELOAD_TABLE")
    lines += [
        "",
        f"Demo-mode proposals this week: {len(wdd)} ({certain} reload(s) ERIC was certain about). Nothing was carried out.",
        "",
        "ERIC watches and tells; it changes nothing in the ETL.",
    ]
    return f"ERIC weekly scorecard {days[0][5:]} to {days[-1][5:]}", "\n".join(lines) + "\n"
