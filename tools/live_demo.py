"""Narrated live demo of Eric in the sandbox. Synthetic data only.

    python tools/live_demo.py                  # full story, resets the sandbox first
    python tools/live_demo.py --fast           # no pauses (rehearsal / tests)
    python tools/live_demo.py --no-reset       # keep whatever is already in the sandbox
    python tools/live_demo.py --open           # open the Eric Console in a browser at the end

The story (six "mornings" plus the guard probes):
    1  a clean file arrives                      -> SUCCESS, STG + PROD loaded, two alerts
    2  next day: changes and one malformed row   -> SUCCESS with a reject (line + column only)
    3  upstream renames a column                 -> FAILED, RUN_FAILED alert, Eric asks for a human
    4  upstream sends a corrected file           -> SUCCESS (a person removed the bad file, Eric never deletes)
    5  an old file and a duplicate re-send       -> old data never overwrites new; the duplicate is skipped
    6  not-synthetic, stray, tampered files      -> REFUSED before anything is loaded (and the PHI guard probes)
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from typing import List, Optional, Set

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.reset_sandbox import reset  # noqa: E402

PAUSE = 2.0
SANDBOX = ROOT / "sandbox"


def banner(text: str) -> None:
    print("\n" + "=" * 72 + f"\n  {text}\n" + "=" * 72, flush=True)
    time.sleep(PAUSE)


def run(*args: str) -> int:
    print(f"\n$ python {' '.join(args)}\n", flush=True)
    return subprocess.call([sys.executable, *args], cwd=str(ROOT))


def eric() -> int:
    code = run("-m", "etl.eric", "--sandbox", str(SANDBOX))
    print(f"\n[eric exit code: {code}]", flush=True)
    return code


def drop(scenario: str, as_of: str) -> None:
    run("tools/sandbox_drop.py", "--scenario", scenario, "--date", as_of, "--sandbox", str(SANDBOX))


def outbox() -> Path:
    return SANDBOX / "alerts" / "outbox"


def show_new_alerts(before: Set[Path]) -> None:
    for p in sorted(set(outbox().glob("*.txt")) - before):
        print(f"\n--- alert: {p.name} ---")
        print(p.read_text(encoding="utf-8"), flush=True)
        time.sleep(PAUSE / 2)


def eric_with_alerts() -> int:
    before = set(outbox().glob("*.txt"))
    code = eric()
    show_new_alerts(before)
    return code


def guard(tool: str, **tool_input: str) -> None:
    payload = json.dumps({"tool_name": tool, "tool_input": tool_input})
    proc = subprocess.run(
        [sys.executable, "tools/phi_guard.py"], input=payload, capture_output=True, text=True, cwd=str(ROOT)
    )
    verdict = "ALLOWED" if proc.returncode == 0 else "BLOCKED"
    print(f"  {verdict:8} {tool}: {tool_input}")
    time.sleep(PAUSE / 2)


def main(argv: Optional[List[str]] = None) -> int:
    global PAUSE, SANDBOX
    ap = argparse.ArgumentParser()
    ap.add_argument("--start-date", default=date.today().isoformat(), help="date of morning 1, YYYY-MM-DD")
    ap.add_argument("--sandbox", type=Path, default=SANDBOX)
    ap.add_argument("--fast", action="store_true")
    ap.add_argument("--no-reset", action="store_true")
    ap.add_argument("--open", action="store_true")
    args = ap.parse_args(argv)
    SANDBOX = args.sandbox
    if args.fast:
        PAUSE = 0.0
    if not args.no_reset:
        print(f"reset: removed {reset(SANDBOX)} item(s) from the sandbox")

    d1 = date.fromisoformat(args.start_date)
    day = [(d1 + timedelta(days=i)).isoformat() for i in range(4)]

    banner(f"MORNING 1 ({day[0]}): a clean file arrives; Eric loads STG + PROD")
    drop("normal", day[0])
    eric_with_alerts()

    banner(f"MORNING 2 ({day[1]}): changes arrive, plus one malformed row")
    drop("changes", day[1])
    eric_with_alerts()

    banner(f"MORNING 3 ({day[2]}): upstream renames a column; the run FAILS and Eric escalates")
    drop("bad_header", day[2])
    eric_with_alerts()

    banner(f"MORNING 4 ({day[2]}, later): a person removes the bad file; upstream sends a corrected one")
    (SANDBOX / "inbox" / f"PATIENT_MEASURE_{day[2].replace('-', '_')}.txt").unlink()
    print("  (a human removed the bad file. Eric never deletes or moves files.)", flush=True)
    drop("normal", day[2])
    eric_with_alerts()

    banner("MORNING 5: an OLD file and a DUPLICATE re-send; the guards hold")
    drop("stale", (d1 - timedelta(days=3)).isoformat())
    eric_with_alerts()
    drop("duplicate", day[3])
    eric_with_alerts()

    banner("MORNING 6: not-synthetic, stray and tampered files: all REFUSED, nothing loaded")
    drop("not_synthetic", day[3])
    drop("stray_file", day[3])
    drop("tampered", (d1 + timedelta(days=5)).isoformat())
    eric_with_alerts()

    banner("PATIENT-DATA GUARD: what an agent is and isn't allowed to do")
    guard("Read", file_path=f"sandbox/inbox/PATIENT_MEASURE_{day[0].replace('-', '_')}.txt")
    guard("Grep", pattern="SYN0001", path="sandbox/inbox")
    guard("Read", file_path="sandbox/prod.db")
    guard("PowerShell", command="python -c \"import sqlite3; sqlite3.connect('sandbox/prod.db')\"")
    guard("Bash", command="sqlite3 anything 'select * from patient_measure'")
    guard("PowerShell", command="Get-Content \\\\fileserver\\epic_drop\\file.txt")
    guard("PowerShell", command="python -m etl.eric")
    guard("Read", file_path="sandbox/runs/latest.json")

    banner("THE CONSOLE: everything above on one screen (counts and statuses only)")
    run("tools/build_console.py", "--sandbox", str(SANDBOX), *(["--open"] if args.open else []))

    banner("Demo complete")
    return 0


if __name__ == "__main__":
    sys.exit(main())
