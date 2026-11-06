"""Approve a synthetic source file: record its SHA-256 fingerprint in the approved-sources list.

    python tools/approve_source.py PATH [--manifest approved_sources.json] [--note TEXT]
    python tools/approve_source.py --list
    python tools/approve_source.py --remove SHA256_PREFIX

Eric accepts a file only if its fingerprint is on this list. Approval is a human decision made
here, on the command line, never by Eric. A file is approved only after it passes the synthetic
gate, so a file with real-looking identifiers cannot be approved.

The default list is approved_sources.json in the project root.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from etl.guardrails import check_synthetic, load_manifest, sha256_file  # noqa: E402

DEFAULT_MANIFEST = ROOT / "approved_sources.json"
DEMO_NOTE_PREFIX = "demo scenario"


def _save(manifest: Path, entries: List[Dict[str, Any]]) -> None:
    manifest.parent.mkdir(parents=True, exist_ok=True)
    tmp = manifest.with_suffix(".tmp")
    tmp.write_text(json.dumps({"version": 1, "files": entries}, indent=2) + "\n", encoding="utf-8")
    os.replace(str(tmp), str(manifest))


def _entries(manifest: Path) -> List[Dict[str, Any]]:
    return list(load_manifest(manifest).values())


def approve(path: Path, manifest: Path = DEFAULT_MANIFEST, note: str = "", verify: bool = True) -> Dict[str, Any]:
    """Add the file's fingerprint to the list. Raises ValueError if it fails the synthetic gate (unless verify=False)."""
    if verify:
        problems = check_synthetic(path)
        if problems:
            where = ", ".join(f"line {ln} {col}" for ln, col, _ in problems[:5])
            raise ValueError(f"not approved: {path.name} does not verify as synthetic ({where})")
    digest = sha256_file(path)
    entry: Dict[str, Any] = {
        "sha256": digest,
        "name": path.name,
        "bytes": path.stat().st_size,
        "note": note,
        "approved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    entries = [e for e in _entries(manifest) if e["sha256"] != digest] + [entry]
    _save(manifest, entries)
    return entry


def remove_demo_entries(manifest: Path) -> int:
    """Drop entries added by demo scenarios (used by reset_sandbox). Permanent entries stay."""
    entries = _entries(manifest)
    keep = [e for e in entries if not str(e.get("note", "")).startswith(DEMO_NOTE_PREFIX)]
    if len(keep) != len(entries):
        _save(manifest, keep)
    return len(entries) - len(keep)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("path", nargs="?", type=Path)
    ap.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    ap.add_argument("--note", default="")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--remove", metavar="SHA256_PREFIX")
    args = ap.parse_args(argv)

    if args.list:
        for e in _entries(args.manifest):
            print(f"{e['sha256'][:12]}  {e['name']}  {e.get('note', '')}")
        return 0
    if args.remove:
        entries = _entries(args.manifest)
        keep = [e for e in entries if not e["sha256"].startswith(args.remove)]
        _save(args.manifest, keep)
        print(f"removed {len(entries) - len(keep)} entr(y/ies)")
        return 0
    if args.path is None:
        ap.error("give a file path, or --list / --remove")
    try:
        entry = approve(args.path, args.manifest, args.note)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"approved {entry['name']} ({entry['sha256'][:12]}...) in {args.manifest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
