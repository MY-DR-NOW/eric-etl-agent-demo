"""Check the committed approved-sources list. Run by CI and by tools/preflight.py.

    python tools/verify_manifest.py

The list is what lets Eric open a file, so a change to it must be reviewable and provable. This check fails if:
  * an entry is malformed, duplicated, or marked as a temporary demo approval
  * an entry has no matching file in synthetic_data/ or tests/fixtures/ (so a reviewer can inspect what was approved)
  * a matching file does not pass the synthetic-data gate
  * a .txt file in those folders is not on the list (unapproved data sitting in the repo)
Reads only the list and those two folders.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from etl.guardrails import check_synthetic, sha256_file  # noqa: E402

SHA = re.compile(r"^[0-9a-f]{64}$")


def verify(manifest: Path, data_dirs: List[Path]) -> List[str]:
    """Return a list of problems; an empty list means the list is sound."""
    try:
        data: Dict[str, Any] = json.loads(manifest.read_text(encoding="utf-8"))
        entries = data["files"]
        if not isinstance(entries, list):
            raise ValueError("files is not a list")
    except (OSError, ValueError, KeyError) as exc:
        return [f"cannot read {manifest.name}: {type(exc).__name__}"]
    problems: List[str] = []
    on_disk = {sha256_file(p): p for d in data_dirs if d.is_dir() for p in sorted(d.glob("*.txt"))}
    seen = set()
    for i, e in enumerate(entries, start=1):
        if not isinstance(e, dict) or not SHA.match(str(e.get("sha256", ""))):
            problems.append(f"entry {i}: missing or malformed sha256")
            continue
        label = f"entry {i} ({e.get('name', '?')})"
        if e["sha256"] in seen:
            problems.append(f"{label}: duplicate fingerprint")
        seen.add(e["sha256"])
        if str(e.get("note", "")).startswith("demo scenario"):
            problems.append(f"{label}: temporary demo approval must not be committed")
        match = on_disk.get(e["sha256"])
        if match is None:
            problems.append(f"{label}: no matching file in the data folders, so it cannot be reviewed")
        elif check_synthetic(match):
            problems.append(f"{label}: file does not pass the synthetic-data gate")
        elif e.get("name") != match.name:
            problems.append(f"{label}: name does not match the file ({match.name})")
        if not str(e.get("note", "")).strip():
            problems.append(f"{label}: note (why it was approved) is empty")
    for digest, path in on_disk.items():
        if digest not in seen:
            problems.append(f"{path.name}: sits in the data folders but is not on the approved list")
    if not entries:
        problems.append("the list is empty: Eric would refuse every file")
    return problems


def main(argv: Optional[List[str]] = None) -> int:
    problems = verify(ROOT / "approved_sources.json", [ROOT / "synthetic_data", ROOT / "tests" / "fixtures"])
    for p in problems:
        print("FAIL", p)
    if problems:
        return 1
    print("approved-sources list: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
