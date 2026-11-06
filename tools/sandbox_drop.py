"""Simulate a morning file delivery into sandbox/inbox. Synthetic data only.

    python tools/sandbox_drop.py                              # today's file, 40 synthetic patients
    python tools/sandbox_drop.py --date 2026-11-06 --with-changes   # same as --scenario changes
    python tools/sandbox_drop.py --scenario bad_header        # upstream renamed a column
    python tools/sandbox_drop.py --scenario bad_extract       # ~30% malformed rows
    python tools/sandbox_drop.py --scenario stale --date 2026-11-01   # older data than already loaded
    python tools/sandbox_drop.py --scenario duplicate         # re-send of the newest file under a new name
    python tools/sandbox_drop.py --source synthetic_data/fake_patient_records_300x2_seed42.txt   # a bigger approved file

Scenarios
    normal       clean file; every row valid
    changes      3 open measures closed, plus 1 malformed row (shows rejects)
    bad_header   header row has a renamed column; Eric must report FAILED
    bad_extract  about 30% of rows malformed; over the bad-row threshold, nothing loads
    stale        valid file whose As_Of_Date is older than what is loaded; nothing is overwritten
    duplicate    byte-identical copy of the newest inbox file; Eric must skip it (NO_FILES)
    not_synthetic  one row has a real-looking Patient_ID; the synthetic gate must REFUSE the whole file
    tampered     a synthetic-looking file whose fingerprint was never approved; Eric must refuse it
    stray_file   notes.txt, a file with a name that is not on the allowlist; Eric must refuse it unread
"""

from __future__ import annotations

import argparse
import shutil
import sys
from datetime import date
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from etl.pipeline import COLUMNS  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "fake_patient_records_40.txt"
IDX = {c: i for i, c in enumerate(COLUMNS)}
SCENARIOS = (
    "normal",
    "changes",
    "bad_header",
    "bad_extract",
    "stale",
    "duplicate",
    "not_synthetic",
    "stray_file",
    "tampered",
)


def build_lines(scenario: str, as_of: str, source: Path = FIXTURE) -> List[str]:
    """Return the file lines for a scenario, built from a synthetic source file (default: the 40-record fixture)."""
    out_lines: List[str] = []
    header_seen = False
    closed = 0
    data_rows = 0
    for line in source.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            out_lines.append(line)
            continue
        if not header_seen:
            header_seen = True
            if scenario == "bad_header":
                line = line.replace("Measure_Code", "Measure_Cd")
            out_lines.append(line)
            continue
        data_rows += 1
        f = line.split("|")
        f[IDX["As_Of_Date"]] = as_of
        if scenario == "changes" and closed < 3 and f[IDX["Is_Open"]] == "1":
            f[IDX["Epic_Status"]] = f[IDX["Payer_Status"]] = "Closed"
            f[IDX["Is_Compliant"]], f[IDX["Is_Open"]] = "1", "0"
            closed += 1
        if scenario == "stale" and f[IDX["Is_Open"]] == "1" and data_rows % 2 == 0:
            f[IDX["Epic_Status"]] = f[IDX["Payer_Status"]] = "Closed"
            f[IDX["Is_Compliant"]], f[IDX["Is_Open"]] = "1", "0"
        if scenario == "not_synthetic" and data_rows == 7:
            f[IDX["Patient_ID"]] = "A7731942"  # shaped like a real record number, on purpose
        if scenario == "bad_extract" and data_rows % 3 == 0:
            f[IDX["DOB"]] = "13/45/1990"  # malformed on purpose
        out_lines.append("|".join(f))

    if scenario == "changes":
        bad = out_lines[-1].split("|")
        bad[IDX["Patient_ID"]] = "SYN0999"
        bad[IDX["DOB"]] = "13/45/1990"  # malformed on purpose
        out_lines.append("|".join(bad))
    return out_lines


def _register(path: Path, sandbox: Path, scenario: str, verify: bool = True) -> None:
    """Stand in for the human approval step: add the file's fingerprint to the approved-sources list."""
    from etl.guardrails import DEMO_MANIFEST_NAME
    from tools.approve_source import DEMO_NOTE_PREFIX, approve

    approve(
        path, sandbox.resolve().parent / DEMO_MANIFEST_NAME, note=f"{DEMO_NOTE_PREFIX}: {scenario}", verify=verify
    )


def drop(sandbox: Path, scenario: str, as_of: str, source: Path = FIXTURE) -> Path:
    """Write the scenario file into <sandbox>/inbox, approve it (except scenarios built to be refused), return its path."""
    inbox = sandbox / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    if scenario == "stray_file":
        out = inbox / "notes.txt"
        out.write_text("meeting notes, not a patient file\n", encoding="utf-8")
        return out
    if scenario == "duplicate":
        existing = sorted(inbox.glob("PATIENT_MEASURE_*.txt"))
        if not existing:
            raise SystemExit("duplicate scenario needs an existing file in the inbox")
        src = existing[-1]
        out = inbox / f"{src.stem}_RESEND.txt"
        shutil.copyfile(str(src), str(out))
        return out  # same bytes as an approved file, so it is approved too
    out = inbox / f"PATIENT_MEASURE_{as_of.replace('-', '_')}.txt"
    out.write_text("\n".join(build_lines(scenario, as_of, source)) + "\n", encoding="utf-8")
    if scenario == "tampered":
        text = out.read_text(encoding="utf-8")
        out.write_text(
            text.replace("|Open|Open|0|1|", "|Closed|Closed|1|0|", 1), encoding="utf-8"
        )  # edited after the fact
        return out  # deliberately not approved
    # not_synthetic is approved without verification so the synthetic gate (not the list) is what stops it
    _register(out, sandbox, scenario, verify=(scenario != "not_synthetic"))
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=date.today().isoformat(), help="As_Of_Date / file date, YYYY-MM-DD")
    ap.add_argument("--scenario", choices=SCENARIOS, default=None)
    ap.add_argument("--with-changes", action="store_true", help="shortcut for --scenario changes")
    ap.add_argument("--sandbox", type=Path, default=ROOT / "sandbox")
    ap.add_argument("--source", type=Path, default=FIXTURE, help="synthetic source file to build the drop from")
    args = ap.parse_args(argv)

    scenario = args.scenario or ("changes" if args.with_changes else "normal")
    out = drop(args.sandbox, scenario, args.date, args.source)
    print(f"dropped {out.name} (scenario: {scenario}) into the sandbox inbox")
    return 0


if __name__ == "__main__":
    sys.exit(main())
