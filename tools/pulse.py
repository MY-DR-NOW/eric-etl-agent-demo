"""ETL Pulse run: collect -> judge -> mail anything new -> write the status board. Every 5 minutes on the VM.

    python tools/pulse.py                              # collect from the live ETL files (VM)
    python tools/pulse.py --snapshot snap.json         # judge a saved snapshot (tests, replays, the laptop)
    python tools/pulse.py --publish "<share folder>"   # also copy the board there (failure is logged, never fatal)

Writes under sandbox/pulse/: latest.json (this run), history.jsonl (one line per run), state.json (what was already mailed),
board.html (the status board people open). A problem is mailed once (by its key); CRITICAL at any hour, WARN in working hours.
Mail follows watch/eric_mail.json like the brief: mode "file" writes the message to sandbox/mail and sends nothing; a message goes
out only when "PULSE" is in send_on. Exit 0 = no open problem, 1 = at least one WARN or CRITICAL is open, 2 = could not run.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import shutil
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import pulse_collect  # noqa: E402
from watch import mailer  # noqa: E402
from watch import pulse as rules  # noqa: E402
from watch import forecast  # noqa: E402
from watch import actions as actions_mod  # noqa: E402
from watch import approval_queue  # noqa: E402
from watch import killswitch  # noqa: E402
from watch import l3 as l3_mod  # noqa: E402
from watch import push as push_mod  # noqa: E402
from watch import storage as storage_mod  # noqa: E402
from watch import writes as writes_mod  # noqa: E402
from watch import runbook as runbook_mod  # noqa: E402

RULES_FILE = ROOT / "watch" / "pulse_rules.json"


# History is cut by date, never by row count: at one run every 5 minutes a day is 288 rows, so a row cap of 400 (or 200 for
# the page) left the early warning, "Seen before" and the 14-day strip with about one or two days.
HISTORY_DAYS = 28  # the early warning needs 5 days of the same type (weekdays or weekends), about 3 weeks for weekends
BOARD_DAYS = 14  # the Control Room strip and track record tiles
HISTORY_TAIL_BYTES = 16 * 1024 * 1024  # only the end of the file is read, so a year of runs does not slow the watch


def _read_history(out: Path, today: date, days: int = HISTORY_DAYS) -> List[Dict[str, Any]]:
    """Runs of the last `days` calendar days before and including `today`, oldest first. A bad line is skipped."""
    path = out / "history.jsonl"
    if not path.exists():
        return []
    with path.open("rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        fh.seek(max(size - HISTORY_TAIL_BYTES, 0))
        lines = fh.read().decode("utf-8", errors="replace").splitlines()
    if size > HISTORY_TAIL_BYTES:
        lines = lines[1:]  # the first line of the tail may be cut in half
    earliest = (today - timedelta(days=days)).isoformat()
    rows: List[Dict[str, Any]] = []
    for line in lines:
        if line.strip():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and str(row.get("now", ""))[:10] >= earliest:
                rows.append(row)
    return rows


def _tables_with_all_rows_bad(snap: Dict[str, Any], share: float) -> Set[str]:
    """Tables where the bad count is at least the share of the source count (the same rule the BAD_ROWS alert uses)."""
    out: Set[str] = set()
    for x in (snap.get("etl") or {}).get("loaded") or []:
        if (
            isinstance(x, dict)
            and int(x.get("src") or 0) > 0
            and int(x.get("bad") or 0) >= share * int(x.get("src") or 0)
        ):
            out.add(str(x.get("table")))
    return out


def _outcome_days(root: Path) -> Optional[int]:
    """How many days have a recorded outcome, if this folder keeps the shadow outcomes. None when it does not."""
    path = root / "sandbox" / "shadow" / "outcomes.jsonl"
    if not path.exists():
        return None
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())


def _note_html(note: Dict[str, Any]) -> str:
    e = html.escape
    seen = ", ".join(note.get("seen") or []) or "none in the last 14 days"
    tracker = ", ".join(note.get("tracker") or []) or "none"
    return (
        f'<div class="why"><b>Why:</b> {e(note["why"])}<br>'
        f"<b>Check:</b> {e(note['check'])}<br>"
        f"<b>Seen before:</b> {e(seen)}<br>"
        f"<b>Tracker:</b> {e(tracker)} &middot; <b>Owner:</b> {e(note['owner'])}</div>"
    )


def _load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _hm(ts: Any) -> str:
    return str(ts)[11:16] if ts else "-"


def _refresh_done(poller: Dict[str, Any]) -> str:
    """Whether the afternoon refresh finished today (a 'tick result: DONE' line), not only the latest tick, which is
    usually WAIT again once the refresh is over."""
    done = int((poller.get("results_today") or {}).get("DONE", 0))
    if not done:
        return "refresh not done yet today"
    at = poller.get("last_done")
    return f"refresh done today at {_hm(at)}" if at else "refresh done today"


def facts(snap: Dict[str, Any]) -> Dict[str, str]:
    """One plain line per process for the board: counts and times only."""
    etl, lock, sftp = snap.get("etl") or {}, snap.get("lock") or {}, snap.get("sftp") or {}
    poller, gate, audit = snap.get("poller") or {}, snap.get("gate") or {}, snap.get("audit") or {}
    runs = sftp.get("runs_today") or []
    new_files = sum(int(r.get("downloaded") or 0) for r in runs)
    loaded = etl.get("loaded") or []
    schema = etl.get("schema") or []
    # A failure counts on the board only until the same table loads later that day (the same rule the alerts use).
    still_open = [
        f
        for f in etl.get("failed") or []
        if not any(
            isinstance(x, dict) and x.get("table") == f.get("table") and str(x.get("ts")) > str(f.get("ts"))
            for x in loaded
        )
    ]
    total = int(etl.get("lines_today") or 0) + int(etl.get("unparsed_today") or 0)
    out = {
        "SFTP": f"{len(runs)} run(s) today, last {_hm(max((r.get('mtime') for r in runs), default=None))}, {new_files} new file(s)",
        "AUDIT": f"last write {_hm(audit.get('mtime'))}",
        "GATE": "morning set loaded"
        if "MORNING_LOADED" in (gate.get("mailed_today") or [])
        else "morning set not confirmed yet",
        "LOADS": f"{len(loaded)} load(s) today, {len(still_open)} failure line(s) not reloaded, last line {_hm(etl.get('last_line'))}",
        "LOCK": (
            f"held by {lock.get('label')} since {_hm(lock.get('started'))}, refreshed {_hm(lock.get('mtime'))}"
            if lock.get("present")
            else "free"
        ),
        "SCHEMA": ", ".join(f"{s.get('target')} {s.get('status')}" for s in schema[-2:]) or "not run today",
        "REFRESH": f"{_refresh_done(poller)}; last tick {_hm(poller.get('last_line'))} ({poller.get('last_result') or '-'}), "
        f"failed loads {poller.get('failed_loads') or 'none'}",
        "FORMAT": f"{etl.get('lines_today') or 0} of {total} line(s) today readable",
    }
    for code in out:
        part = {
            "SFTP": sftp,
            "AUDIT": audit,
            "GATE": gate,
            "LOADS": etl,
            "LOCK": lock,
            "SCHEMA": etl,
            "REFRESH": poller,
            "FORMAT": etl,
        }[code]
        if part.get("readable") is False:
            out[code] = "Eric cannot read this source"
    return out


COLORS = {"OK": "#1a7f37", "WARN": "#b26b00", "CRITICAL": "#c62828", "UNKNOWN": "#6b7280"}
WORDS = {"OK": "OK", "WARN": "Look", "CRITICAL": "Act now", "UNKNOWN": "No data"}


def board_html(
    snap: Dict[str, Any],
    alerts: Sequence[rules.Alert],
    status: Dict[str, str],
    history: Sequence[Dict[str, Any]],
    notes: Optional[Dict[str, Dict[str, Any]]] = None,
    drill: bool = False,
) -> str:
    notes = notes or {}
    drill_banner = (
        '<div class="banner" style="background:#6b4bd6">DRILL: practice alert, nothing is wrong</div>' if drill else ""
    )
    e = html.escape
    f = facts(snap)
    worst = max(status.values(), key=lambda s: rules.LEVEL_RANK[s]) if status else "UNKNOWN"
    cards = "".join(
        f'<div class="card" style="border-top:6px solid {COLORS[status[code]]}">'
        f'<div class="name">{e(name)}</div><div class="state" style="color:{COLORS[status[code]]}">{WORDS[status[code]]}</div>'
        f'<div class="fact">{e(f[code])}</div></div>'
        + ('<div class="arrow">&rarr;</div>' if i < len(rules.PROCESSES) - 1 else "")
        for i, (code, name) in enumerate(rules.PROCESSES)
    )
    rows = (
        "".join(
            f'<tr><td><span class="pill" style="background:{COLORS[a.level]}">{WORDS[a.level]}</span></td>'
            f"<td>{e(dict(rules.PROCESSES)[a.process])}</td>"
            f"<td><b>{e(a.title)}</b><br>{e(a.detail)}"
            + (_note_html(notes[a.key]) if a.key in notes else "")
            + f"</td><td>{e(a.todo)}</td></tr>"
            for a in alerts
        )
        or '<tr><td colspan="4">No open problems.</td></tr>'
    )
    today = str(snap.get("now", ""))[:10]
    marks = "".join(
        f'<span class="tick" title="{e(str(h.get("now"))[11:16])}: {e(str(h.get("worst")))}" '
        f'style="background:{COLORS.get(str(h.get("worst")), "#6b7280")}"></span>'
        for h in history
        if str(h.get("now", "")).startswith(today)
    )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta http-equiv="refresh" content="300">
<title>Eric ETL Pulse</title>
<style>
body{{font-family:Segoe UI,Arial,sans-serif;margin:24px;color:#1f2328;background:#f6f8fa}}
h1{{margin:0 0 4px;font-size:22px}} .sub{{color:#57606a;margin-bottom:18px}}
.banner{{padding:12px 16px;border-radius:8px;color:#fff;font-weight:600;margin-bottom:18px}}
.flow{{display:flex;flex-wrap:wrap;align-items:stretch;gap:6px;margin-bottom:22px}}
.card{{background:#fff;border-radius:8px;padding:10px 12px;width:150px;box-shadow:0 1px 3px rgba(0,0,0,.12)}}
.name{{font-weight:600;font-size:14px}} .state{{font-weight:700;margin:4px 0}} .fact{{font-size:12px;color:#57606a}}
.arrow{{align-self:center;color:#8c959f;font-size:20px}}
table{{border-collapse:collapse;width:100%;background:#fff;border-radius:8px;overflow:hidden}}
td,th{{text-align:left;padding:8px 10px;border-bottom:1px solid #d0d7de;font-size:13px;vertical-align:top}}
.pill{{color:#fff;border-radius:10px;padding:2px 8px;font-size:12px;white-space:nowrap}}
.ticks{{display:flex;gap:2px;margin:6px 0 20px}} .tick{{width:8px;height:22px;border-radius:2px;display:inline-block}}
.foot{{color:#57606a;font-size:12px;margin-top:16px}}
</style></head><body>
<h1>Eric ETL Pulse</h1>
<div class="sub">Checked {e(str(snap.get("now", ""))[:16].replace("T", " "))} MST &middot; checks every 5 minutes &middot;
counts, times and table names only</div>
{drill_banner}<div class="banner" style="background:{COLORS[worst]}">Overall: {WORDS[worst]} &middot; {len(alerts)} open item(s)</div>
<div class="flow">{cards}</div>
<div class="name">Today, one mark per check</div><div class="ticks">{marks}</div>
<table><tr><th>Level</th><th>Process</th><th>What Eric sees</th><th>What to do</th></tr>{rows}</table>
<div class="foot">Eric watches and tells; it changes nothing in the ETL. Rules: watch/pulse.py, thresholds: watch/pulse_rules.json.</div>
</body></html>
"""


def mail_body(
    new: Sequence[rules.Alert],
    open_count: int,
    cleared: Sequence[str],
    notes: Optional[Dict[str, Dict[str, Any]]] = None,
) -> str:
    notes = notes or {}
    lines: List[str] = []
    for a in new:
        lines += [
            f"[{a.level}] {dict(rules.PROCESSES)[a.process]}: {a.title}",
            f"  {a.detail}",
            f"  What to do: {a.todo}",
        ]
        if a.key in notes:
            n = notes[a.key]
            seen = ", ".join(n.get("seen") or []) or "none in the last 14 days"
            lines += [
                f"  Why: {n['why']}",
                f"  Check: {n['check']}",
                f"  Seen before: {seen}",
                f"  Tracker: {', '.join(n.get('tracker') or []) or 'none'}",
            ]
        lines.append("")
    lines.append(f"Open problems now: {open_count}.")
    if cleared:
        lines.append("Cleared since the last check: " + "; ".join(cleared))
    lines.append("Status board: C:\\ERIC\\sandbox\\pulse\\board.html on the VM (and the share copy if published).")
    return "\n".join(lines) + "\n"


FEED_FILES = {
    "latest.json": ("pulse", "latest.json"),
    "history.jsonl": ("pulse", "history.jsonl"),
    "would_have_done.jsonl": ("pulse", "would_have_done.jsonl"),
    "l3_dry_run.jsonl": ("pulse", "l3_dry_run.jsonl"),
    "control_room.html": ("pulse", "control_room.html"),
    "outcomes.jsonl": ("shadow", "outcomes.jsonl"),
}


def publish_feed(root: Path, publish: Path, storage_reading: Optional[Dict[str, Any]] = None) -> List[str]:
    """Copy ERIC's team feed into publish/feed (copies only; ERIC's own files are not changed).

    Names are fixed and listed in FEED_FILES. Shadow day records are not copied. Also writes team.html, the static team page
    (five fixed questions, answered from the same check, no model).
    """
    feed = publish / "feed"
    feed.mkdir(parents=True, exist_ok=True)
    copied: List[str] = []
    for name, (folder, src_name) in FEED_FILES.items():
        src = root / "sandbox" / folder / src_name
        if src.exists():
            shutil.copyfile(str(src), str(feed / name))
            copied.append(name)
    from tools import team_page  # lazy: team_page imports the web tool, which imports this module

    if storage_reading:  # the parsed summary (sizes, levels, days to full); no host or table names
        (feed / "storage.json").write_text(json.dumps(storage_reading, indent=1, sort_keys=True), encoding="utf-8")
        copied.append("storage.json")
    ctx = team_page.load(root)
    (feed / "team.html").write_text(team_page.page(ctx), encoding="utf-8")
    copied.append("team.html")
    return copied


def run(
    root: Path,
    snap: Dict[str, Any],
    settings: Optional[mailer.MailSettings],
    transport: mailer.Transport,
    publish: Optional[Path] = None,
    drill: bool = False,
    push_sender: Optional[Callable[[str, str, str], Tuple[bool, str]]] = None,
    publish_feed_on: bool = False,
) -> int:
    out = root / "sandbox" / "pulse"
    out.mkdir(parents=True, exist_ok=True)
    now = datetime.fromisoformat(str(snap["now"]))
    overrides = _load_json(RULES_FILE, {})
    state_file = out / "state.json"
    first_run = not state_file.exists()
    state: Dict[str, Any] = _load_json(state_file, {})
    poller = snap.get("poller") or {}
    known_failed = list(state.get("known_failed", []))
    if first_run:  # a refresh that failed before Eric watched is history, not news
        known_failed = list(poller.get("failed_loads") or [])
    prior_history = _read_history(out, now.date(), HISTORY_DAYS)
    today_text = str(snap["now"])[:10]
    # Column names: compare today with the last normal day's names. The reference is fixed for the whole day, so an alert
    # does not clear itself at the next run. It is rolled forward only at the first run of a new day.
    header_latest: Dict[str, List[str]] = dict(state.get("header_latest", {}))
    header_frozen: Dict[str, List[str]] = dict(state.get("header_frozen", {}))
    if state.get("header_day") != today_text:
        header_frozen = dict(header_latest)
    alerts = rules.judge(snap, known_failed, overrides, prior_history, header_frozen)
    status = rules.process_status(snap, alerts)
    try:
        book = runbook_mod.load_runbook()
    except (OSError, ValueError) as exc:  # a bad runbook must not stop the watch; the alerts still go out without words
        print(f"runbook not used: {type(exc).__name__}")
        book = {"alerts": {}, "causes": {}}
    notes = runbook_mod.explain_all(book, alerts, prior_history, str(snap["now"])[:10])
    proposals: List[Any] = []
    try:  # demo mode: what ERIC would do. Nothing is carried out; a failure here never stops the watch.
        proposals = actions_mod.plan(
            snap,
            alerts,
            now,
            notes,
            audit_ready=set(str(t) for t in snap["audit_ready"]) if isinstance(snap.get("audit_ready"), list) else None,
            attempts={str(k): int(v) for k, v in snap["registry_attempts"].items()}
            if isinstance(snap.get("registry_attempts"), dict)
            else None,
            reloaded_today=actions_mod.reloaded_today_from_log(out, str(snap["now"])[:10])
            | writes_mod.executed_tables(root, str(snap["now"])[:10]),
        )
        actions_mod.record(out, proposals, now)
        env_name = approval_queue.DEMO if drill else writes_mod.target_env()  # a drill never targets a real environment
        approval_queue.sync(root, proposals, env_name, now)  # queued for a person; nothing is carried out here
    except Exception as exc:
        print(f"actions not planned: {type(exc).__name__}")
    mailed: Dict[str, str] = dict(state.get("mailed", {}))
    previous: Dict[str, str] = dict(state.get("open", {}))
    new = [a for a in alerts if a.key not in mailed and rules.mail_now(a, now, overrides)]
    cleared = [previous[k] for k in previous if k not in {a.key for a in alerts}]
    result = "nothing new to send"
    if new and settings is not None and "PULSE" in settings.send_on:
        top = new[0]
        more = f" (+{len(new) - 1} more)" if len(new) > 1 else ""
        tag = "[DRILL] " if drill else ""
        subject = f"{tag}Eric ETL Pulse: {top.level} - {top.title}{more}"
        result = mailer.deliver(
            settings,
            subject,
            ("PRACTICE ALERT (drill): nothing is wrong with the ETL.\n\n" if drill else "")
            + mail_body(new, len(alerts), cleared, notes),
            root / "sandbox" / "mail",
            now,
            transport,
        )
    if not result.startswith("not sent"):  # a message that failed to go out is tried again at the next run
        for a in new:
            mailed[a.key] = now.isoformat(timespec="seconds")
    # A mailed key is forgotten after 3 days unless the problem is still open (then it must not be mailed again).
    cutoff = (now - timedelta(days=3)).isoformat(timespec="seconds")
    open_keys = {a.key for a in alerts}
    mailed = {k: v for k, v in mailed.items() if v >= cutoff or k in open_keys}
    known = sorted(set(int(x) for x in known_failed) | set(int(x) for x in (poller.get("failed_loads") or [])))
    new_state = {"mailed": mailed, "known_failed": known, "open": {a.key: a.title for a in alerts}}
    bad_today = _tables_with_all_rows_bad(snap, float(rules.rules_with(overrides)["bad_share_warn"]))
    for table, info in ((snap.get("headers") or {}).get("files") or {}).items():
        if isinstance(info, dict) and info.get("names_ok") and table not in bad_today:
            header_latest[table] = list(info.get("columns") or [])
    new_state["header_latest"] = header_latest
    new_state["header_frozen"] = header_frozen
    new_state["header_day"] = today_text
    pushed: Dict[str, str] = dict(state.get("pushed", {}))
    push_note = "push off"
    if push_sender is not None:
        sent = failed = 0
        for a in alerts:
            if a.level != rules.CRITICAL or a.key in pushed:
                continue
            ok, _why = push_mod.send_alert(a, push_sender, drill)  # the reason holds only an error class name
            if ok:
                pushed[a.key] = now.isoformat(timespec="seconds")
                sent += 1
            else:
                failed += 1
        pushed = {k: v for k, v in pushed.items() if v >= cutoff or k in open_keys}
        push_note = f"push {sent} sent, {failed} failed"
    new_state["pushed"] = pushed
    state_file.write_text(json.dumps(new_state, indent=1, sort_keys=True), encoding="utf-8")
    worst = max(status.values(), key=lambda s: rules.LEVEL_RANK[s])
    record = {
        "now": snap["now"],
        "worst": worst,
        "status": status,
        "alerts": [a.key for a in alerts],
        "new": [a.key for a in new],
        "mail": result,
        "marks": forecast.marks(snap),
    }
    with open(str(out / "history.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")
    history = _read_history(out, now.date(), BOARD_DAYS)
    (out / "latest.json").write_text(
        json.dumps({"snapshot": snap, "status": status, "alerts": [a.__dict__ for a in alerts]}, indent=1),
        encoding="utf-8",
    )
    page = board_html(snap, alerts, status, history, notes, drill)
    (out / "board.html").write_text(page, encoding="utf-8")
    storage_reading: Optional[Dict[str, Any]] = None
    try:  # off unless a person names the storage monitor's folder; any problem means "not connected"
        storage_dir = os.environ.get("ERIC_STORAGE_DIR", "").strip()
        storage_reading = storage_mod.read_latest(Path(storage_dir)) if storage_dir else None
    except Exception as exc:
        print(f"storage not read: {type(exc).__name__}")
    try:  # Level 3 dry run: what ERIC would do to run the day, written beside what the ETL's own tools did. Nothing is carried out.
        l3_mod.record(out, l3_mod.plan(snap, now, storage_reading), now)
    except Exception as exc:
        print(f"L3 dry run not recorded: {type(exc).__name__}")
    try:  # the Control Room is extra: if it cannot be built, the board, mail and push still run
        from tools import control_room

        room = control_room.build(
            snap,
            alerts,
            status,
            history,
            notes,
            facts(snap),
            rules.rules_with(overrides),
            drill=drill,
            mail_on=bool(settings is not None and settings.mode == "send" and "PULSE" in settings.send_on),
            push_on=push_sender is not None,
            outcome_days=_outcome_days(root),
            eta=forecast.eta_line(prior_history, now.date(), forecast.marks(snap)),
            kill_on=killswitch.is_stopped(root),
            proposals=proposals,
            storage=storage_reading,
        )
        (out / "control_room.html").write_text(room, encoding="utf-8")
    except Exception as exc:
        print(f"control room not built: {type(exc).__name__}")
    if publish is not None:
        try:
            shutil.copyfile(str(out / "board.html"), str(publish / "eric_board.html"))
            if (out / "control_room.html").exists():
                shutil.copyfile(str(out / "control_room.html"), str(publish / "eric_control_room.html"))
        except OSError as exc:
            print(f"board not published: {type(exc).__name__}")
        if (
            publish_feed_on
        ):  # off unless asked: copies of ERIC's own files for the team page, the web tool and the scorecard
            try:
                copied = publish_feed(root, publish, storage_reading)
                print(f"feed published: {len(copied)} file(s)")
            except (
                Exception
            ) as exc:  # the feed is extra: whatever goes wrong, the watch, mail and board are already done
                print(f"feed not published: {type(exc).__name__}")
    print(f"pulse {now:%H:%M}: {worst}; {len(alerts)} open, {len(new)} new; mail: {result}; {push_note}")
    for a in alerts:
        print(f"  {a.level:8} {a.process:7} {a.title}")
    return 1 if alerts else 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--snapshot", type=Path, help="judge this saved snapshot instead of collecting")
    ap.add_argument("--publish", type=Path, help="folder to copy board.html into (as eric_board.html)")
    ap.add_argument(
        "--publish-feed", action="store_true", help="also copy the team feed into <publish>/feed (needs --publish)"
    )
    args = ap.parse_args(argv)
    if args.publish_feed and args.publish is None:
        print("--publish-feed needs --publish")
        return 2
    try:
        settings = mailer.load_settings()
    except ValueError as exc:
        print(f"mail settings refused: {exc}")
        return 2
    snap = _load_json(args.snapshot, None) if args.snapshot else pulse_collect.collect(datetime.now())
    if not isinstance(snap, dict) or "now" not in snap:
        print("snapshot not readable")
        return 2
    try:
        push_cfg = push_mod.load_push_settings()
        push_sender = push_mod.make_sender(push_cfg)
    except (OSError, ValueError) as exc:
        print(f"push not set up: {type(exc).__name__}")  # alerts still mail and show on the board
        push_sender = None
    return run(
        ROOT,
        snap,
        settings,
        mailer.smtp_transport,
        args.publish,
        push_sender=push_sender,
        publish_feed_on=args.publish_feed,
    )


if __name__ == "__main__":
    sys.exit(main())
