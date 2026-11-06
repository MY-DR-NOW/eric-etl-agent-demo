"""Wipe the demo sandbox so a demo starts from a clean state. Synthetic data only.

    python tools/reset_sandbox.py --yes

Deletes everything inside the sandbox folder (inbox, work, stg.db, prod.db,
alerts, runs, logs, console). It refuses to run on any folder not named
"sandbox", and refuses without --yes. For humans and demo scripts. Eric never runs this.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def reset(sandbox: Path) -> int:
    """Delete the contents of the sandbox folder; return the number of top-level items removed."""
    if sandbox.name != "sandbox":
        raise SystemExit(f"refusing: {sandbox} is not a folder named 'sandbox'")
    if not sandbox.is_dir():
        return 0
    removed = 0
    for item in sandbox.iterdir():
        if item.is_dir():
            # A folder can be held open by another program (Explorer, a file pane). Empty it and carry on;
            # an empty folder left behind is harmless because Eric re-creates what it needs.
            shutil.rmtree(str(item), ignore_errors=True)
            if item.exists():
                leftover = [p for p in item.rglob("*") if p.is_file()]
                if leftover:
                    raise SystemExit(
                        f"could not remove {len(leftover)} file(s) under {item}; close programs using them"
                    )
                print(f"note: could not remove the empty folder {item.name} (in use); contents are gone")
        else:
            item.unlink()
        removed += 1
    from etl.guardrails import DEMO_MANIFEST_NAME
    from tools.approve_source import remove_demo_entries

    root = sandbox.resolve().parent
    demo = root / DEMO_MANIFEST_NAME  # temporary demo-scenario approvals go with the sandbox
    if demo.exists():
        demo.unlink()
    manifest = root / "approved_sources.json"
    if manifest.exists():
        remove_demo_entries(manifest)  # tidy up entries left by older versions
    return removed


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sandbox", type=Path, default=ROOT / "sandbox")
    ap.add_argument("--yes", action="store_true", help="confirm the wipe")
    args = ap.parse_args(argv)
    if not args.yes:
        print("this deletes everything in the sandbox; re-run with --yes")
        return 2
    print(f"removed {reset(args.sandbox)} item(s) from {args.sandbox}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
