"""Operating-system limits and the access report. All data is synthetic."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "fake_patient_records_40.txt"
NAME = "PATIENT_MEASURE_2026_11_09.txt"
WINDOWS = sys.platform == "win32"

# Runs in a child process with NO Python audit hook, so only Windows itself can stop these actions.
CHILD = r"""
import json, subprocess, sys
sys.path.insert(0, sys.argv[1])
from etl.oslimits import apply_job_limits
out = {"applied": apply_job_limits(int(sys.argv[2]))}
def attempt(name, fn):
    try:
        fn()
        out[name] = "allowed"
    except MemoryError:
        out[name] = "blocked:MemoryError"
    except OSError as exc:
        out[name] = "blocked:" + type(exc).__name__
if out["applied"]:
    attempt("subprocess", lambda: subprocess.run([sys.executable, "-c", "print(1)"], capture_output=True))
    attempt("shell", lambda: subprocess.run("echo hi", shell=True, capture_output=True))
    import _winapi
    attempt("winapi_createprocess", lambda: _winapi.CreateProcess(None, "cmd /c echo hi", None, None, False, 0, None, None, None))
    attempt("big_allocation", lambda: bytearray(400 * 1024 * 1024))
    attempt("small_allocation", lambda: bytearray(1024 * 1024))
print(json.dumps(out))
"""


class JobLimitTest(unittest.TestCase):
    def run_child(self, memory_mb: int = 100) -> dict:
        proc = subprocess.run(
            [sys.executable, "-c", CHILD, str(ROOT), str(memory_mb)], capture_output=True, text=True, timeout=60
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-1500:])
        return json.loads(proc.stdout.strip().splitlines()[-1])

    @unittest.skipUnless(WINDOWS, "job objects are a Windows feature")
    def test_windows_itself_stops_new_processes_and_big_allocations(self) -> None:
        out = self.run_child()
        self.assertTrue(out["applied"])
        for name in ("subprocess", "shell", "winapi_createprocess"):
            self.assertTrue(out[name].startswith("blocked"), (name, out[name]))
        self.assertEqual(out["big_allocation"], "blocked:MemoryError")
        self.assertEqual(out["small_allocation"], "allowed")

    @unittest.skipIf(WINDOWS, "only checks the fallback on other systems")
    def test_other_systems_report_not_applied_and_carry_on(self) -> None:
        self.assertFalse(self.run_child()["applied"])


class AccessReportTest(unittest.TestCase):
    def run_eric(self, files: dict) -> dict:
        with tempfile.TemporaryDirectory() as d:
            sb = Path(d) / "sandbox"
            (sb / "inbox").mkdir(parents=True)
            for name, data in files.items():
                (sb / "inbox" / name).write_bytes(data)
            manifest = Path(d) / "approved_sources.json"
            from tools.approve_source import approve

            approve(FIXTURE, manifest, note="test")
            proc = subprocess.run(
                [sys.executable, "-m", "etl.eric", "--sandbox", str(sb)],
                capture_output=True,
                text=True,
                cwd=str(ROOT),
                timeout=120,
            )
            self.assertIn(proc.returncode, (0, 1), proc.stderr[-1500:])
            report = json.loads((sb / "runs" / "access_report.json").read_text(encoding="utf-8"))
            report["_exit"] = proc.returncode
            return report

    def test_report_lists_exactly_the_data_files_that_were_read(self) -> None:
        r = self.run_eric({NAME: FIXTURE.read_bytes()})
        self.assertEqual(r["inbox_files_read"], [NAME])
        self.assertEqual(r["actions_blocked"], 0)
        self.assertTrue(r["guard_installed"])
        self.assertEqual(r["os_job_limits"], WINDOWS)
        self.assertEqual(r["writes_by_area"].get("inbox", 0), 0)
        self.assertLessEqual(
            set(r["reads_by_area"]) | set(r["writes_by_area"]), {"code", "python", "sandbox", "inbox", "work"}
        )

    def test_a_refused_file_is_never_opened_for_reading_by_the_pipeline_copy_step(self) -> None:
        # one approved file, one stray file: the stray one must not appear among the files read
        r = self.run_eric({NAME: FIXTURE.read_bytes(), "notes.txt": b"UNIQUE_CONTENT_MARKER"})
        self.assertEqual(r["inbox_files_read"], [NAME])
        self.assertNotIn("notes.txt", json.dumps(r))

    def test_report_contains_no_patient_values(self) -> None:
        text = json.dumps(self.run_eric({NAME: FIXTURE.read_bytes()}))
        for value in ("SYN0", "TEST0", "Synthetic"):
            self.assertNotIn(value, text)


if __name__ == "__main__":
    unittest.main()
