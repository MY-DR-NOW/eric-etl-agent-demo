"""Regression: the runtime guard must not break Python's own lazy imports, and must still block other folder listings.

Found by running the scripted demo on a network share: the first cycle failed with GuardViolation inside datetime.strptime,
because Python re-listed the project folder (a sys.path entry) after a demo file had just been dropped there.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

PRELUDE = """
import os, sys
from pathlib import Path
sys.path.insert(0, {root!r})
tmp = Path({tmp!r})
sys.path.insert(0, str(tmp))
(tmp / "sandbox").mkdir(exist_ok=True)
(tmp / "etl").mkdir(exist_ok=True)
(tmp / "m0.py").write_text("X = 1\\n")
(tmp / "secret.txt").write_text("x")
import m0  # fills Python's folder-listing cache for tmp BEFORE the guard is installed
from etl.guardrails import install_runtime_guard, GuardViolation
install_runtime_guard([tmp / "etl"], tmp / "sandbox")
"""


def run(body: str) -> "subprocess.CompletedProcess[str]":
    with tempfile.TemporaryDirectory() as d:
        script = PRELUDE.format(root=str(ROOT), tmp=d) + textwrap.dedent(body)
        return subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60)


class ImportListingTest(unittest.TestCase):
    def test_a_lazy_stdlib_import_works_after_the_import_folder_changed(self) -> None:
        proc = run(
            """
            import importlib
            importlib.invalidate_caches()  # what a changed folder does: Python must re-list it on the next import
            from datetime import datetime
            print(datetime.strptime("2026-11-09", "%Y-%m-%d").year)
            """
        )
        self.assertEqual(proc.stdout.strip(), "2026", proc.stderr[-800:])

    def test_listing_an_import_folder_is_allowed(self) -> None:
        proc = run("print(len(os.listdir(str(tmp))) > 0)")
        self.assertEqual(proc.stdout.strip(), "True", proc.stderr[-800:])

    def test_listing_any_other_folder_is_still_blocked(self) -> None:
        proc = run(
            """
            try:
                os.listdir(str(tmp.parent))
                print("allowed")
            except GuardViolation:
                print("blocked")
            """
        )
        self.assertEqual(proc.stdout.strip(), "blocked", proc.stderr[-800:])

    def test_reading_a_file_in_the_import_folder_is_still_checked(self) -> None:
        proc = run(
            """
            try:
                open(str(tmp / "secret.txt")).read()
                print("allowed")
            except GuardViolation:
                print("blocked")
            """
        )
        self.assertEqual(proc.stdout.strip(), "blocked", proc.stderr[-800:])


if __name__ == "__main__":
    unittest.main()
