"""ERIC Control Room: one page for the ETL day, ERIC's reasoning, and its track record. Built from the pulse's own files.

    Built by tools/pulse.py after each run into sandbox/pulse/control_room.html (and copied to the share with --publish).
    Inputs only: the snapshot, this run's alerts, the last days of history, the runbook notes. Reads no ETL file.
Counts, times, table names and fixed words only. Inline CSS and SVG, no scripts, no external links. Prints on one landscape page.
"""

from __future__ import annotations

import html
from datetime import datetime, timedelta
from typing import Any, Dict, List, Mapping, Optional, Sequence

from watch import storage as storage_mod

PROCESSES = (
    ("SFTP", "SFTP downloads"),
    ("AUDIT", "File audit"),
    ("GATE", "Morning gate"),
    ("LOADS", "Table loads"),
    ("LOCK", "ETL lock"),
    ("SCHEMA", "Schema check"),
    ("REFRESH", "Afternoon refresh"),
    ("FORMAT", "ETL log format"),
)
# Same colours and words as the board (tools/pulse.py).
COLORS = {"OK": "#1a7f37", "WARN": "#b26b00", "CRITICAL": "#c62828", "UNKNOWN": "#6b7280"}
WORDS = {"OK": "OK", "WARN": "Look", "CRITICAL": "Act now", "UNKNOWN": "No data"}
RANK = {"OK": 0, "UNKNOWN": 1, "WARN": 2, "CRITICAL": 3}

# The rule that fired, in words, for each alert kind. Thresholds are read from the rules in use, never guessed.
RULE_TEXT = {
    "LOCK_STALE": "lock not refreshed for {lock_stale_minutes} min",
    "LONG_RUN": "run holds the lock for {long_run_hours} h or more",
    "BAD_ROWS": "bad rows at or above {bad_share_warn} x the source count",
    "ETL_SILENT": "no ETL log line by {etl_silent_after_weekday} on a weekday",
    "ETL_QUIET": "lock fresh but no log line for {etl_quiet_minutes} min",
    "SFTP_NOTHING_NEW": "every run today downloaded nothing, after {sftp_nothing_new_after}",
    "AUDIT_BEHIND": "downloads newer than the audit's last write by {audit_behind_minutes} min",
    "POLLER_SILENT": "no poller tick for {poller_silent_minutes} min in the poller window",
    "FORMAT": "at least {format_unreadable_share} of today's lines unreadable, from {format_min_lines} lines",
}


def _e(text: Any) -> str:
    return html.escape(str(text))


def _pick(alert_key: str) -> str:
    return alert_key.split(":", 1)[0]


def rule_text(key: str, rules: Mapping[str, Any]) -> str:
    template = RULE_TEXT.get(_pick(key))
    if not template:
        return "see watch/pulse.py for the rule"
    try:
        return template.format(**{k: rules[k] for k in rules})
    except (KeyError, IndexError, ValueError):
        return "see watch/pulse.py for the rule"


def _day_worst(rows: Sequence[Mapping[str, Any]], code: str) -> str:
    worst: Optional[str] = None
    for r in rows:
        st = str((r.get("status") or {}).get(code, "UNKNOWN"))
        if st not in RANK:
            st = "UNKNOWN"
        if worst is None or RANK[st] > RANK[worst]:
            worst = st
    return worst or "UNKNOWN"


def _timeline(today_rows: Sequence[Mapping[str, Any]], now: datetime) -> str:
    width, lane_h, left = 980, 34, 140
    height = lane_h * len(PROCESSES) + 34
    parts = [f'<svg viewBox="0 0 {width + left} {height}" width="100%" role="img" aria-label="Today by process">']
    for i, (code, name) in enumerate(PROCESSES):
        y = 12 + i * lane_h
        parts.append(f'<text x="0" y="{y + 12}" class="lane">{_e(name)}</text>')
        parts.append(f'<line x1="{left}" x2="{left + width}" y1="{y + 16}" y2="{y + 16}" class="grid"/>')
    for h in range(0, 25, 3):
        x = left + width * h / 24
        parts.append(f'<text x="{x:.0f}" y="{height - 4}" class="tick" text-anchor="middle">{h:02d}:00</text>')
    for r in today_rows:
        try:
            t = datetime.fromisoformat(str(r.get("now")))
        except ValueError:
            continue
        x = left + width * (t.hour * 60 + t.minute) / 1440
        for i, (code, _) in enumerate(PROCESSES):
            st = str((r.get("status") or {}).get(code, "UNKNOWN"))
            parts.append(
                f'<circle cx="{x:.1f}" cy="{12 + i * lane_h + 8}" r="4" fill="{COLORS.get(st, COLORS["UNKNOWN"])}">'
                f"<title>{_e(f'{t:%H:%M}')} {_e(code)}: {_e(WORDS.get(st, st))}</title></circle>"
            )
        if r.get("new"):
            parts.append(
                f'<line x1="{x:.1f}" x2="{x:.1f}" y1="6" y2="{height - 20}" class="raised">'
                f"<title>{_e(f'{t:%H:%M}')} new alert: {_e(', '.join(str(k) for k in r['new']))}</title></line>"
            )
    nx = left + width * (now.hour * 60 + now.minute) / 1440
    parts.append(f'<line x1="{nx:.1f}" x2="{nx:.1f}" y1="0" y2="{height - 20}" class="now"/>')
    parts.append("</svg>")
    return "".join(parts)


def _strip(history: Sequence[Mapping[str, Any]], today: str) -> str:
    days: List[str] = []
    d0 = datetime.fromisoformat(today)
    for back in range(13, -1, -1):
        days.append((d0 - timedelta(days=back)).date().isoformat())
    rows_by_day: Dict[str, List[Mapping[str, Any]]] = {d: [] for d in days}
    for r in history:
        day = str(r.get("now", ""))[:10]
        if day in rows_by_day:
            rows_by_day[day].append(r)
    out = ['<table class="strip"><tr><th></th>']
    out += [f"<th>{_e(d[5:])}</th>" for d in days]
    out.append("</tr>")
    for code, name in PROCESSES:
        out.append(f"<tr><td>{_e(name)}</td>")
        for d in days:
            rows = rows_by_day[d]
            if not rows:
                out.append('<td><span class="cell" style="background:#e5e7eb" title="no checks"></span></td>')
                continue
            st = _day_worst(rows, code)
            out.append(f'<td><span class="cell" style="background:{COLORS[st]}" title="{_e(WORDS[st])}"></span></td>')
        out.append("</tr>")
    out.append("</table>")
    return "".join(out)


def _age(n: Mapping[str, Any]) -> str:
    days = int(n.get("open_days") or 1)
    if days < 2:
        return "<b>Open:</b> since today"
    since = str(n.get("since", ""))[5:].replace("-", "/")
    word = f"Open for {days} days in a row (since {_e(since)})"
    return f'<b style="color:#c62828">{word}: a person should settle this</b>' if days >= 3 else f"<b>{word}</b>"


def _reasoning(alerts: Sequence[Any], notes: Mapping[str, Mapping[str, Any]], rules: Mapping[str, Any]) -> str:
    if not alerts:
        return '<div class="calm">Nothing open. ERIC has no reason to act.</div>'
    cards = []
    for a in alerts:
        n = notes.get(a.key, {})
        seen = ", ".join(n.get("seen") or []) or "none in the last 14 days"
        tracker = ", ".join(n.get("tracker") or []) or "none"
        cards.append(
            f'<div class="reason" style="border-left:6px solid {COLORS[a.level]}">'
            f'<div><span class="pill" style="background:{COLORS[a.level]}">{_e(WORDS[a.level])}</span> '
            f"<b>{_e(a.title)}</b></div>"
            f"<div><b>Saw:</b> {_e(a.detail)}</div>"
            f"<div><b>Rule:</b> {_e(rule_text(a.key, rules))}</div>"
            f"<div><b>Why:</b> {_e(n.get('why', 'see the detail'))}</div>"
            f"<div><b>Check:</b> {_e(n.get('check', ''))}</div>"
            f"<div><b>Fix:</b> {_e(n.get('fix', a.todo))}</div>"
            f"<div><b>Seen before:</b> {_e(seen)} &middot; <b>Tracker:</b> {_e(tracker)}</div>"
            f"<div>{_age(n)}</div>"
            "</div>"
        )
    return "".join(cards)


def _storage(reading: Optional[Mapping[str, Any]]) -> str:
    lines = storage_mod.headroom_lines(reading) if reading else []
    if not reading or not lines:
        return '<div class="calm">Not connected yet: ERIC has no storage monitor summary to read.</div>'
    items = "".join(f"<li>{_e(x)}</li>" for x in lines)
    return (
        f'<div class="panel"><div class="sub">Storage monitor summary of {_e(reading.get("date", ""))}: '
        f"{_e(reading.get('overall', ''))}</div><ul>{items}</ul></div>"
    )


def _would_do(proposals: Sequence[Any]) -> str:
    if not proposals:
        return '<div class="calm">Nothing to propose.</div>'
    rows = []
    for p in proposals:
        checks = "".join(
            f"<li>{_e(c.name)}: <b>{_e(c.status)}</b>{(' (' + _e(c.detail) + ')') if c.detail else ''}</li>"
            for c in p.checks
        )
        rows.append(
            '<div class="reason">'
            f"<div><b>{_e(p.title)}</b> &middot; {_e(p.status)}</div>"
            + (f"<ul>{checks}</ul>" if checks else "")
            + "</div>"
        )
    return (
        '<div class="sub">Demo mode: ERIC only says what it would do. Nothing is carried out, and a person approves anything real.</div>'
        + "".join(rows)
    )


def build(
    snap: Mapping[str, Any],
    alerts: Sequence[Any],
    status: Mapping[str, str],
    history: Sequence[Mapping[str, Any]],
    notes: Mapping[str, Mapping[str, Any]],
    facts: Mapping[str, str],
    rules: Mapping[str, Any],
    drill: bool = False,
    mail_on: bool = False,
    push_on: bool = False,
    outcome_days: Optional[int] = None,
    eta: str = "",
    kill_on: bool = False,
    proposals: Sequence[Any] = (),
    storage: Optional[Mapping[str, Any]] = None,
) -> str:
    now = datetime.fromisoformat(str(snap["now"]))
    today = now.date().isoformat()
    worst = max(status.values(), key=lambda s: RANK[s]) if status else "UNKNOWN"
    today_rows = [r for r in history if str(r.get("now", ""))[:10] == today]
    raised = sorted({str(k) for r in history for k in (r.get("new") or [])})
    mails = sum(1 for r in history if str(r.get("mail", "")).startswith("sent"))
    flow = "".join(
        f'<div class="card{" pulse" if status.get(code) in ("CRITICAL", "WARN") else ""}" '
        f'style="border-top:6px solid {COLORS[status.get(code, "UNKNOWN")]}">'
        f'<div class="name">{_e(name)}</div>'
        f'<div class="state" style="color:{COLORS[status.get(code, "UNKNOWN")]}">{_e(WORDS[status.get(code, "UNKNOWN")])}</div>'
        f'<div class="fact">{_e(facts.get(code, ""))}</div></div>'
        + ('<div class="arrow">&rarr;</div>' if i < len(PROCESSES) - 1 else "")
        for i, (code, name) in enumerate(PROCESSES)
    )
    tiles = [
        ("Checks run", str(len(history))),
        ("Days with checks", str(len({str(r.get("now", ""))[:10] for r in history}))),
        ("Alerts raised (distinct)", str(len(raised))),
        ("Mails sent", str(mails)),
        ("Outcomes recorded", "not available" if outcome_days is None else str(outcome_days)),
    ]
    tile_html = "".join(
        f'<div class="tile"><div class="tv">{_e(v)}</div><div class="tl">{_e(k)}</div></div>' for k, v in tiles
    )
    banner = '<div class="drill">DRILL: practice alert, nothing is wrong</div>' if drill else ""
    health = (
        f"Last check {_e(f'{now:%H:%M}')}"
        f" &middot; next check in 5 min"
        f" &middot; mail {'on' if mail_on else 'off'}"
        f" &middot; phone push {'on' if push_on else 'off'}"
        f" &middot; kill switch {'ON (watch-only)' if kill_on else 'off'}"
    )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta http-equiv="refresh" content="300">
<title>ERIC Control Room</title>
<style>
body{{font-family:Segoe UI,Arial,sans-serif;margin:20px 26px;color:#1f2328;background:#f6f8fa}}
h1{{margin:0;font-size:26px}} .top{{display:flex;justify-content:space-between;align-items:center;gap:16px}}
.badge{{color:#fff;font-weight:700;font-size:20px;border-radius:12px;padding:10px 18px}}
.sub{{color:#57606a;font-size:13px;margin:4px 0 14px}}
.drill{{background:#6b4bd6;color:#fff;font-weight:700;padding:8px 14px;border-radius:8px;margin-bottom:12px}}
.flow{{display:flex;flex-wrap:wrap;align-items:stretch;gap:6px;margin:8px 0 16px}}
.card{{background:#fff;border-radius:8px;padding:9px 11px;width:150px;box-shadow:0 1px 3px rgba(0,0,0,.12)}}
.pulse{{animation:glow 2s ease-in-out infinite}}
@keyframes glow{{0%,100%{{box-shadow:0 0 0 rgba(198,40,40,0)}}50%{{box-shadow:0 0 0 6px rgba(198,40,40,.18)}}}}
.name{{font-weight:600;font-size:14px}} .state{{font-weight:700;margin:3px 0}} .fact{{font-size:12px;color:#57606a}}
.arrow{{align-self:center;color:#8c959f;font-size:20px}}
h2{{font-size:16px;margin:18px 0 6px}}
.panel{{background:#fff;border-radius:8px;padding:12px 14px;box-shadow:0 1px 3px rgba(0,0,0,.08)}}
.lane{{font-size:12px;fill:#57606a}} .grid{{stroke:#d0d7de}} .tick{{font-size:10px;fill:#8c959f}}
.raised{{stroke:#c62828;stroke-width:1.5;stroke-dasharray:4 3}} .now{{stroke:#1f2328;stroke-width:1.5}}
.strip{{border-collapse:separate;border-spacing:3px}} .strip th{{font-size:11px;color:#57606a;font-weight:500}}
.strip td{{font-size:12px}} .cell{{display:inline-block;width:22px;height:16px;border-radius:3px}}
.reason{{background:#fff;border-radius:8px;padding:10px 12px;margin-bottom:8px;font-size:13px;line-height:1.45}}
.pill{{color:#fff;border-radius:10px;padding:2px 8px;font-size:12px}}
.calm{{color:#1a7f37;font-weight:600}}
.tiles{{display:flex;gap:10px;flex-wrap:wrap}} .tile{{background:#fff;border-radius:8px;padding:10px 14px;min-width:150px}}
.tv{{font-size:22px;font-weight:700}} .tl{{font-size:12px;color:#57606a}}
.foot{{color:#57606a;font-size:12px;margin-top:14px}}
@media print{{@page{{size:landscape;margin:8mm}} body{{margin:0;background:#fff}} .pulse{{animation:none}} h2{{margin-top:8px}}}}
</style></head><body>
<div class="top"><div><h1>ERIC Control Room</h1>
<div class="sub">Checked {_e(f"{now:%Y-%m-%d %H:%M}")} MST &middot; {health}</div><div class="sub"><b>Morning early warning:</b> {_e(eta or "no estimate")}</div></div>
<div class="badge" style="background:{COLORS[worst]}">Overall: {_e(WORDS[worst])} &middot; {len(alerts)} open</div></div>
{banner}
<div class="flow">{flow}</div>
<h2>Today, one mark per check</h2>
<div class="panel">{_timeline(today_rows, now)}</div>
<h2>ERIC's reasoning on open items</h2>
{_reasoning(alerts, notes, rules)}
<h2>What ERIC would do (demo mode)</h2>
{_would_do(proposals)}
<h2>Storage headroom</h2>
{_storage(storage)}
<h2>Last 14 days (worst state per day)</h2>
<div class="panel">{_strip(history, today)}</div>
<h2>Track record (last 14 days)</h2>
<div class="tiles">{tile_html}</div>
<div class="foot">ERIC watches and tells; it changes nothing in the ETL. Counts, times and table names only.
Rules: watch/pulse.py, thresholds: watch/pulse_rules.json. Runbook: watch/runbook.json.</div>
</body></html>
"""
