"""ETL drill: show ERIC catching a practice problem, in a sandbox folder only. Nothing real is read or changed.

    python tools/drill.py --list
    python tools/drill.py --scenario request_limit [--open]
    python tools/drill.py --scenario all

Each scenario is a synthetic snapshot from tests/fixtures/pulse/, with its dates moved to today (times unchanged). It is judged by
the same code as the live pulse, in sandbox/drill/. Every drill output is marked DRILL: the board has a banner, the mail subject
starts [DRILL], and the mail says it is a practice alert. The drill clears its own old state first, so the alert always shows as new.
The real sandbox/pulse folder is never touched; the guard below refuses to run anywhere else.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import pulse as run_pulse  # noqa: E402
from watch import mailer  # noqa: E402
from watch import push as push_mod  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "pulse"
DRILL_ROOT = ROOT / "sandbox" / "drill"
FIXTURE_DAY = date(2026, 12, 3)  # the day the fixtures were written for
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")

# name -> (fixture file, one-line description, alert key prefix expected, or "" for none)
SCENARIOS: Dict[str, Any] = {
    "all_ok": ("ok_weekday", "A normal weekday morning: nothing open.", ""),
    "request_limit": (
        "request_limit",
        "A table failed on the database request limit and was not reloaded.",
        "LOAD_FAILED",
    ),
    "reload_certain": (
        "request_limit_certain",
        "A failed table with the REQUEST_LIMIT cause, file complete, ETL quiet: ERIC is certain and shows 'would reload'.",
        "LOAD_FAILED",
    ),
    "bad_rows": ("bad_rows", "Three tables flagged every row bad (columns no longer match).", "BAD_ROWS"),
    "lock_stale": ("stale_lock", "The ETL lock has not been refreshed; every other run is blocked.", "LOCK_STALE"),
    "sftp_nothing_new": ("sftp_nothing_new", "The downloader found nothing new by the cutoff.", "SFTP_NOTHING_NEW"),
    "column_drift": (
        "column_drift",
        "One table's column names changed since the last normal day (ETL-051 style).",
        "COLUMNS",
    ),
    "morning_late": (
        "morning_late",
        "Morning past its usual first load, with nothing loaded yet (early warning).",
        "BEHIND",
    ),
}


def _shift(value: Any, days: int) -> Any:
    """Moves every date in the snapshot by the same number of days. Times and words are left alone."""
    if isinstance(value, str):
        return DATE.sub(lambda m: (date.fromisoformat(m.group(0)) + timedelta(days=days)).isoformat(), value)
    if isinstance(value, list):
        return [_shift(v, days) for v in value]
    if isinstance(value, dict):
        return {k: _shift(v, days) for k, v in value.items()}
    return value


def check_root(root: Path) -> Path:
    """Refuses any folder except sandbox/drill, and never the real sandbox/pulse."""
    root = Path(root).resolve()
    if root.name != "drill" or root.parent.name != "sandbox":
        raise ValueError("the drill only runs in a folder named sandbox/drill")
    real_pulse = (ROOT / "sandbox" / "pulse").resolve()
    if (root / "sandbox" / "pulse").resolve() == real_pulse:
        raise ValueError("the drill would write to the real sandbox/pulse")
    return root


def load_snapshot(name: str, today: Optional[date] = None) -> Dict[str, Any]:
    if name not in SCENARIOS:
        raise ValueError(f"unknown scenario: {name}")
    fixture = FIXTURES / f"{SCENARIOS[name][0]}.json"
    snap = json.loads(fixture.read_text(encoding="utf-8"))
    delta = (today or date.today()) - FIXTURE_DAY
    shifted: Dict[str, Any] = _shift(snap, delta.days)
    return shifted


def seed_history(root: Path, today: date) -> None:
    """Ten earlier days of the same kind (weekday or weekend) with normal morning times, so the early warning has a usual to compare."""
    rows: List[Dict[str, Any]] = []
    d = today - timedelta(days=1)
    want_weekend = today.weekday() >= 5
    while len(rows) < 10:
        if (d.weekday() >= 5) == want_weekend:
            i = len(rows)
            rows.append(
                {
                    "now": f"{d.isoformat()}T10:00:00",
                    "worst": "OK",
                    "status": {},
                    "alerts": [],
                    "new": [],
                    "mail": "nothing new to send",
                    "marks": {"sftp_first": f"06:{10 + i % 3:02d}", "load_first": f"07:{30 + i % 5:02d}"},
                }
            )
        d -= timedelta(days=1)
    out = root / "sandbox" / "pulse"
    out.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(r, sort_keys=True) + "\n" for r in rows]
    (out / "history.jsonl").write_text("".join(lines), encoding="utf-8")


def seed_columns(root: Path, today: date) -> None:
    """The last normal day had the old column names; today's fixture has the new one."""
    out = root / "sandbox" / "pulse"
    out.mkdir(parents=True, exist_ok=True)
    yesterday = (today - timedelta(days=1)).isoformat()
    state = {"header_latest": {"MDN__DEMO_COLS": ["ID", "NAME", "OLD_COL"]}, "header_day": yesterday}
    (out / "state.json").write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")


def run_drill(
    name: str,
    root: Path = DRILL_ROOT,
    today: Optional[date] = None,
    transport: Any = None,
    push_sender: Any = None,
) -> int:
    """Runs one scenario through the real pulse code, in the drill folder. Returns the pulse exit code (0 or 1)."""
    root = check_root(root)
    shutil.rmtree(root / "sandbox" / "pulse", ignore_errors=True)  # fresh state: the alert is always new
    shutil.rmtree(root / "sandbox" / "approvals", ignore_errors=True)  # and the approval queue starts empty
    settings = mailer.MailSettings("file", (), ("PULSE",), "")  # drill mail is written to a file, never sent
    snap = load_snapshot(name, today)
    if SCENARIOS[name][2] == "BEHIND":
        seed_history(root, today or date.today())
    if SCENARIOS[name][2] == "COLUMNS":
        seed_columns(root, today or date.today())
    send = transport or (lambda smtp, to, text: None)
    return run_pulse.run(root, snap, settings, send, None, drill=True, push_sender=push_sender)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--list", action="store_true", help="list the scenarios")
    ap.add_argument("--scenario", help="a scenario name, or 'all'")
    ap.add_argument("--open", action="store_true", help="open the drill board in the default browser")
    ap.add_argument("--push", action="store_true", help="also send the drill alert to the phone (only if push is on)")
    args = ap.parse_args(argv)
    if args.list or not args.scenario:
        for name, (_, text, _) in SCENARIOS.items():
            print(f"{name:18} {text}")
        return 0
    names = list(SCENARIOS) if args.scenario == "all" else [args.scenario]
    for name in names:
        if name not in SCENARIOS:
            print(f"unknown scenario: {name} (use --list)")
            return 2
    push_sender = None
    if args.push:
        try:
            push_sender = push_mod.make_sender(push_mod.load_push_settings())
        except (OSError, ValueError) as exc:
            print(f"push not set up: {type(exc).__name__}")
        if push_sender is None:
            print("push is off (watch/eric_mail.json push.enabled), so the drill sends no push")
    for name in names:
        print(f"-- drill: {name}")
        run_drill(name, push_sender=push_sender)
    board = DRILL_ROOT / "sandbox" / "pulse" / "board.html"
    if args.open and board.exists():
        import webbrowser

        webbrowser.open(board.as_uri())
    return 0


if __name__ == "__main__":
    sys.exit(main())
