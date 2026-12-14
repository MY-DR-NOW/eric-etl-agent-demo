"""Turn the ERIC kill switch on or off, or show its state. Only a person runs this.

    python tools/kill.py status
    python tools/kill.py on --reason "checking a failed load"
    python tools/kill.py off

On: ERIC watches and tells but does not act (every action calls the guard first). The switch is the file ERIC_STOP in
the folder of the mail settings (ERIC_MAIL_SETTINGS, outside the install), or at ERIC_STOP_FILE, or in the ERIC folder; the setting
ERIC_KILL=1 also turns it on. Fail safe: if the file's state cannot be read, the switch counts as on.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from watch import killswitch  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def main(argv: Optional[Sequence[str]] = None, root: Path = ROOT) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=["status", "on", "off"])
    ap.add_argument("--reason", default="", help="plain words, up to 120 characters (for 'on')")
    args = ap.parse_args(argv)
    try:
        if args.command == "status":
            print(killswitch.status_line(root))
        else:
            print(killswitch.set_stopped(root, args.command == "on", args.reason))
            if args.command == "on" and not killswitch.survives_reinstall(root):
                print(
                    "note: the stop file is inside the ERIC folder, so a reinstall or rollback removes it. "
                    "Set ERIC_MAIL_SETTINGS (or ERIC_STOP_FILE) first to keep it outside."
                )
    except (ValueError, OSError) as exc:
        print(f"not changed: {type(exc).__name__}")
        return 2
    return 0 if args.command != "status" else (1 if killswitch.is_stopped(root) else 0)


if __name__ == "__main__":
    raise SystemExit(main())
