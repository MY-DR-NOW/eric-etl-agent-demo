"""Generate a larger SYNTHETIC patient-measure file in the same layout as fake_patient_records_40.txt.

    python tools/generate_fake_data.py                       # 300 patients, 2 measures each
    python tools/generate_fake_data.py --patients 1000 --measures 3 --seed 7 --as-of 2026-11-05
    python tools/generate_fake_data.py --out synthetic_data/my_file.txt --no-approve

Everything is invented: IDs are SYN####, MRNs are TEST####, payers are "Synthetic Health Plan X",
names come from a short list of common first and last names combined at random (so any match to a
real person is coincidence). Output is deterministic for a given --seed.

By default the file is also written into the approved-sources list (tools/approve_source.py) after
it passes the synthetic gate, so Eric will accept it when it is dropped in the inbox.
"""

from __future__ import annotations

import argparse
import random
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from etl.pipeline import COLUMNS  # noqa: E402

FIRST = [
    "Olivia",
    "Liam",
    "Emma",
    "Noah",
    "Ava",
    "Elijah",
    "Sophia",
    "Mateo",
    "Isabella",
    "Lucas",
    "Mia",
    "Ethan",
    "Amelia",
    "James",
    "Harper",
    "Benjamin",
    "Evelyn",
    "Henry",
    "Abigail",
    "Alexander",
    "Ella",
    "Daniel",
    "Scarlett",
    "Michael",
    "Grace",
    "Sebastian",
    "Chloe",
    "Jack",
    "Victoria",
    "Owen",
    "Riley",
    "Levi",
    "Aria",
    "Samuel",
    "Lily",
    "David",
    "Zoey",
    "Julian",
    "Nora",
    "Isaac",
]
LAST = [
    "Carter",
    "Brooks",
    "Reed",
    "Parker",
    "Hayes",
    "Morgan",
    "Bell",
    "Rivera",
    "Cooper",
    "Ward",
    "Foster",
    "Bennett",
    "Price",
    "Collins",
    "Gray",
    "Hughes",
    "Ross",
    "Kelly",
    "Sanders",
    "Wood",
    "Bailey",
    "Powell",
    "Long",
    "Perry",
    "Russell",
    "Bryant",
    "Griffin",
    "Diaz",
    "Butler",
    "Simmons",
    "Coleman",
    "Jenkins",
    "Fisher",
    "West",
    "Stone",
    "Wells",
    "Ford",
    "Mills",
    "Graham",
    "Ortiz",
]
MEASURES = [
    ("AWV", "Annual Wellness Visit"),
    ("BCS", "Breast Cancer Screening"),
    ("COL", "Colorectal Cancer Screening"),
    ("CCS", "Cervical Cancer Screening"),
    ("CBP", "Controlling High Blood Pressure"),
    ("HBD", "Hemoglobin A1c Control"),
]
PAYERS = ["Synthetic Health Plan A", "Synthetic Health Plan B", "Synthetic Health Plan C"]
LOBS = ["Medicare Advantage", "Medicaid", "Commercial"]
MARKER = "# SYNTHETIC TEST DATA ONLY"


def generate(patients: int, measures: int, seed: int, as_of: str, start_id: int = 1001) -> List[str]:
    """Return the full file as lines (marker, header, rows). Deterministic for a seed."""
    if not 1 <= measures <= len(MEASURES):
        raise ValueError(f"--measures must be 1..{len(MEASURES)}")
    rng = random.Random(seed)
    today = date.fromisoformat(as_of)
    lines = [
        f"{MARKER}: {patients} fictional patients; not real PHI.",
        "# Pipe-delimited fields. All identifiers are invented.",
        "|".join(COLUMNS),
    ]
    for i in range(patients):
        n = start_id + i
        pid, mrn = f"SYN{n:04d}", f"TEST{100000 + n}"
        dob = today - timedelta(days=rng.randint(18 * 365, 90 * 365))
        age = (today - dob).days // 365
        sex = rng.choice("MF")
        payer, lob = rng.choice(PAYERS), rng.choice(LOBS)
        provider, dept = f"PROV{rng.randint(1, 8):03d}", f"DEPT{rng.randint(1, 5):03d}"
        first, last = rng.choice(FIRST), rng.choice(LAST)
        for code, name in rng.sample(MEASURES, measures):
            visit = (today - timedelta(days=rng.randint(5, 450))).isoformat()
            roll = rng.random()
            if roll < 0.12:
                eligible, status, comp, is_open = "0", "Not Eligible", "0", "0"
            elif roll < 0.42:
                eligible, status, comp, is_open = "1", "Closed", "1", "0"
            else:
                eligible, status, comp, is_open = "1", "Open", "0", "1"
            lines.append(
                "|".join(
                    [
                        pid,
                        mrn,
                        first,
                        last,
                        dob.isoformat(),
                        str(age),
                        sex,
                        payer,
                        lob,
                        code,
                        name,
                        eligible,
                        status,
                        status,
                        comp,
                        is_open,
                        visit,
                        provider,
                        dept,
                        as_of,
                    ]
                )
            )
    return lines


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--patients", type=int, default=300)
    ap.add_argument("--measures", type=int, default=2, help="measure rows per patient (1-6)")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--as-of", default="2026-11-05")
    ap.add_argument(
        "--start-id", type=int, default=1001, help="first patient number (SYN0001-SYN0040 are the 40-record file)"
    )
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--no-approve", action="store_true", help="do not add the file to the approved-sources list")
    args = ap.parse_args(argv)

    out = args.out or (
        ROOT / "synthetic_data" / f"fake_patient_records_{args.patients}x{args.measures}_seed{args.seed}.txt"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = generate(args.patients, args.measures, args.seed, args.as_of, args.start_id)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {out} ({len(lines) - 3} data rows)")
    if not args.no_approve:
        from tools.approve_source import approve

        entry = approve(out, ROOT / "approved_sources.json", note="generated by tools/generate_fake_data.py")
        print(f"approved: sha256 {entry['sha256'][:12]}...")
    return 0


if __name__ == "__main__":
    sys.exit(main())
