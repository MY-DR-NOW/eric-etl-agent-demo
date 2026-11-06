"""Demo tooling: scenario files, sandbox reset, and the Eric Console. All data is synthetic."""

from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path

from etl.eric import run_cycle
from tools.build_console import build_html
from tools.reset_sandbox import reset
from tools.sandbox_drop import SCENARIOS, build_lines, drop

FIXTURE = Path(__file__).parent / "fixtures" / "fake_patient_records_40.txt"


class ScenarioTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.sb = Path(self._tmp.name) / "sandbox"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def cycle(self, scenario: str, as_of: str) -> dict:
        drop(self.sb, scenario, as_of)
        summary, _ = run_cycle(self.sb)
        return summary

    def test_normal_then_changes_shows_reject_and_updates(self) -> None:
        self.assertEqual(self.cycle("normal", "2026-11-09")["status"], "SUCCESS")
        s = self.cycle("changes", "2026-11-10")
        self.assertEqual(s["status"], "SUCCESS")
        self.assertEqual(s["rejects_total"], 1)
        self.assertEqual(s["files"][0]["rows_updated"], 40)

    def test_bad_header_fails_with_exit_code_1(self) -> None:
        drop(self.sb, "bad_header", "2026-11-09")
        summary, code = run_cycle(self.sb)
        self.assertEqual((summary["status"], code), ("FAILED", 1))
        self.assertIn("header", summary["files"][0]["message"])
        kinds = sorted(p.name.split("-")[-1] for p in (self.sb / "alerts" / "outbox").glob("*.txt"))
        self.assertEqual(kinds, ["FILE_RECEIVED.txt", "RUN_FAILED.txt"])

    def test_bad_extract_over_threshold_loads_nothing(self) -> None:
        drop(self.sb, "bad_extract", "2026-11-09")
        summary, code = run_cycle(self.sb)
        self.assertEqual((summary["status"], code), ("FAILED", 1))
        self.assertIn("nothing loaded", summary["files"][0]["message"])
        self.assertEqual(summary["files"][0]["rows_inserted"], 0)

    def test_stale_file_never_overwrites_newer_data(self) -> None:
        self.cycle("normal", "2026-11-09")
        s = self.cycle("stale", "2026-11-01")
        self.assertEqual(s["status"], "SUCCESS")
        self.assertEqual((s["files"][0]["rows_inserted"], s["files"][0]["rows_updated"]), (0, 0))

    def test_duplicate_resend_is_skipped(self) -> None:
        self.cycle("normal", "2026-11-09")
        s = self.cycle("duplicate", "2026-11-09")
        self.assertEqual(s["status"], "NO_FILES")

    def test_every_scenario_builds_a_header(self) -> None:
        for name in SCENARIOS:
            if name != "duplicate":
                self.assertTrue(
                    any(
                        line.startswith("Patient_ID|") or "Patient_ID|" in line
                        for line in build_lines(name, "2026-11-09")
                    )
                )


class ResetTest(unittest.TestCase):
    def test_refuses_folder_not_named_sandbox(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "keep.txt").write_text("x")
            with self.assertRaises(SystemExit):
                reset(Path(d))
            self.assertTrue((Path(d) / "keep.txt").exists())

    def test_wipes_contents_of_sandbox(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            sb = Path(d) / "sandbox"
            (sb / "inbox").mkdir(parents=True)
            (sb / "inbox" / "a.txt").write_text("x")
            (sb / "prod.db").write_text("x")
            self.assertEqual(reset(sb), 2)
            self.assertEqual(list(sb.iterdir()), [])


class ConsoleTest(unittest.TestCase):
    def test_console_shows_statuses_and_no_patient_values(self) -> None:
        names = {line.split("|")[2] for line in FIXTURE.read_text(encoding="utf-8").splitlines()[3:] if "|" in line}
        with tempfile.TemporaryDirectory() as d:
            sb = Path(d) / "sandbox"
            for scenario, as_of in (("normal", "2026-11-09"), ("changes", "2026-11-10"), ("bad_header", "2026-11-11")):
                drop(sb, scenario, as_of)
                run_cycle(sb)
            page = build_html(sb)
        for expected in ("SUCCESS", "FAILED", "RUN_FAILED", "BLOCKED", "Eric ETL Console"):
            self.assertIn(expected, page)
        for name in names:
            self.assertIsNone(re.search(r"" + re.escape(name) + r"", page), name)
        self.assertNotIn("SYN00", page)  # no patient ids
        self.assertNotIn("http://", page)
        self.assertNotIn("https://", page)  # loads nothing from the network

    def test_console_with_empty_sandbox(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            self.assertIn("no runs yet", build_html(Path(d) / "sandbox"))


if __name__ == "__main__":
    unittest.main()
