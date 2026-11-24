"""Dead-man check: is Eric's daily chain alive, and is any load failure still open? Read-only; sends nothing.

    python tools/deadman.py                 # now; run about 12:30, after the 12:05 copies and the 12:10 shadow task
    python tools/deadman.py --now "2026-11-13 12:30"

Checks, each OK or PROBLEM:
  audit copy    the newest audit copy reaches today's --expect-by time (default 12:00; via its last event or copy stamp)
  load list     same for the load list (only if a load list has ever been copied)
  shadow run    sandbox/shadow/days.jsonl has a record for today, written today
  brief         sandbox/brief/brief_<today>_1200.txt exists
  open failures any file from the last --days days (default 3) that failed to load and was never loaded after
  mail test     send mode only: a successful tools/mail_selftest.py message in the last 7 days
  vm tasks      with --check-tasks (on the VM): expected scheduled tasks present, enabled, no forbidden flags
Writes sandbox/deadman/status_<today>.txt and appends sandbox/deadman/history.jsonl. Exit 0 = all OK, 1 = at least one PROBLEM, 2 = could not run.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import check_vm_tasks, mail_selftest  # noqa: E402
from watch import mailer, shadow  # noqa: E402
from watch.events import read_events  # noqa: E402
from watch.loads import Load, load_covered, read_loads  # noqa: E402

GRACE = timedelta(minutes=5)
ARRIVAL_STAGES = ("SFTP", "SDRIVE", "PRELOAD")  # audit stages that record a file arriving
ARRIVALS_BY = time(9, 0)  # on a weekday, some arrival must be on record by now
MAIL_PROOF_DAYS = 7  # in send mode a successful test message is needed this recently
Check = Tuple[str, bool, str]  # name, ok, plain words


def _reach_check(name: str, reach: Optional[datetime], due: datetime) -> Check:
    if reach is None:
        return (name, False, "no copy found")
    if reach + GRACE < due:
        return (name, False, f"stale: reaches {reach:%Y-%m-%d %H:%M}, needed {due:%Y-%m-%d %H:%M}")
    return (name, True, f"reaches {reach:%Y-%m-%d %H:%M}")


def open_failures(loads: Sequence[Load], today: date, days: int) -> List[Tuple[date, str]]:
    """(file day, table) that failed in the window and have no later LOADED for the same table and file day."""
    since = today - timedelta(days=days - 1)
    out = set()
    for f in loads:
        if f.status != "FAILED" or f.file_day < since or f.file_day > today:
            continue
        if not any(
            x.status == "LOADED" and x.table == f.table and x.file_day == f.file_day and x.ts > f.ts for x in loads
        ):
            out.add((f.file_day, f.table))
    return sorted(out)


def arrivals_check(events: Sequence[Any], today: date, now: datetime) -> Optional[Check]:
    """Weekday check: by ARRIVALS_BY some file arrival must be on record for today. Catches an audit that stopped writing."""
    if today.weekday() >= 5 or now < datetime.combine(today, ARRIVALS_BY):
        return None
    seen = sum(1 for e in events if e.stage in ARRIVAL_STAGES and e.ts.date() == today)
    if seen:
        return ("arrivals today", True, f"{seen} arrival(s) on record for today")
    return (
        "arrivals today",
        False,
        "no file arrival on record for today by 09:00: the audit may have stopped. "
        "Check the audit task and the watcher",
    )


def mail_check(root: Path, now: datetime, settings: Optional[mailer.MailSettings]) -> Optional[Check]:
    """Send mode only: a successful test message must be on record in the last MAIL_PROOF_DAYS days."""
    if settings is None or settings.mode != "send":
        return None
    last = mail_selftest.last_success(root)
    if last is None:
        return (
            "mail test",
            False,
            "mail is in send mode but no successful test message is on record: run tools\\mail_selftest.py",
        )
    age = (now - last).days
    if age > MAIL_PROOF_DAYS:
        return ("mail test", False, f"last successful test message was {age} day(s) ago: run tools\\mail_selftest.py")
    return ("mail test", True, f"last successful test message {last:%Y-%m-%d %H:%M}")


def run_checks(
    root: Path,
    now: datetime,
    expect_by: time,
    days: int,
    mail_settings: Optional[mailer.MailSettings] = None,
    task_problems: Optional[List[str]] = None,
) -> List[Check]:
    today = now.date()
    due = min(now, datetime.combine(today, expect_by))
    checks: List[Check] = []

    copy = shadow.latest_copy(root / "sandbox" / "audit_copy")
    events = read_events(copy).events if copy else []
    reach = shadow.covered_until(events, shadow.observed_until(copy)) if copy else None
    checks.append(_reach_check("audit copy", reach, due))
    arrivals = arrivals_check(events, today, now)
    if arrivals is not None:
        checks.append(arrivals)

    mail = mail_check(root, now, mail_settings)
    if mail is not None:
        checks.append(mail)
    if task_problems is not None:  # None = not checked (only the VM checks its own tasks)
        checks.append(
            (
                "vm tasks",
                not task_problems,
                "; ".join(task_problems) if task_problems else "expected tasks present and unchanged",
            )
        )

    lcopy = shadow.latest_copy(root / "sandbox" / "load_copy", "loads")
    loads: List[Load] = []
    if lcopy is not None:
        loads, _, _ = read_loads(lcopy)
        checks.append(_reach_check("load list", load_covered(loads, shadow.observed_until(lcopy)), due))

    if now >= datetime.combine(today, time(12, 10)) + GRACE:
        rec_ok = False
        days_file = root / "sandbox" / "shadow" / "days.jsonl"
        if days_file.exists():
            for line in days_file.read_text(encoding="utf-8").splitlines():
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("day") == today.isoformat():
                    rec_ok = True
        checks.append(
            (
                "shadow run",
                rec_ok,
                "record for today" if rec_ok else "no record for today: the 12:10 task did not run or failed",
            )
        )
        brief = root / "sandbox" / "brief" / f"brief_{today.isoformat()}_1200.txt"
        checks.append(("brief", brief.exists(), "written" if brief.exists() else "no 12:00 brief for today"))

    if lcopy is not None:
        stuck = open_failures(loads, today, days)
        if stuck:
            names = ", ".join(f"{t} ({d:%m/%d})" for d, t in stuck)
            checks.append(
                ("open failures", False, f"{len(stuck)} file(s) failed to load and were never loaded: {names}")
            )
        else:
            checks.append(("open failures", True, f"none in the last {days} day(s)"))
    return checks


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--now", help="YYYY-MM-DD HH:MM (default: the clock)")
    ap.add_argument("--expect-by", default="12:00")
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--check-tasks", action="store_true", help="also check the VM scheduled tasks (run on the VM)")
    args = ap.parse_args(argv)
    now = datetime.strptime(args.now, "%Y-%m-%d %H:%M") if args.now else datetime.now().replace(second=0, microsecond=0)
    h, m = args.expect_by.split(":")
    try:
        try:
            settings = mailer.load_settings()
        except ValueError:
            settings = None
        tasks = check_vm_tasks.task_problems() if args.check_tasks else None
        checks = run_checks(args.root, now, time(int(h), int(m)), args.days, settings, tasks)
    except (OSError, ValueError) as exc:
        print("dead-man check could not run: " + type(exc).__name__)
        return 2
    bad = [c for c in checks if not c[1]]
    lines = [f"Eric dead-man check {now:%Y-%m-%d %H:%M} MST: {'ALL OK' if not bad else f'{len(bad)} PROBLEM(S)'}"]
    lines += [f"  {'OK     ' if ok else 'PROBLEM'} {name}: {text}" for name, ok, text in checks]
    text = "\n".join(lines) + "\n"
    out = args.root / "sandbox" / "deadman"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"status_{now:%Y-%m-%d}.txt").write_text(text, encoding="utf-8")
    # History keeps every run's problem names (the status file keeps only the last run of the day), so the scorecard can
    # show a day that was judged while the chain had a gap.
    entry = {
        "ts": now.strftime("%Y-%m-%d %H:%M"),
        "day": f"{now:%Y-%m-%d}",
        "ok": not bad,
        "problems": [c[0] for c in bad],
    }
    with open(str(out / "history.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")
    print(text, end="")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
