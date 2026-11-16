"""Eric morning cycle, alerts and PHI guard. All data is synthetic."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from etl.alerts import AlertBlocked, render
from etl.eric import run_cycle
from tests.test_pipeline import HEADER, SENTINEL_NAME, row
from tools.phi_guard import check, check_strict

FIXTURE = Path(__file__).parent / "fixtures" / "fake_patient_records_40.txt"
MARK = "# SYNTHETIC TEST DATA ONLY\n"


class EricCycleTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.sb = Path(self._tmp.name) / "sandbox"
        (self.sb / "inbox").mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def alerts(self) -> list:
        return sorted(p.name.split("-")[-1] for p in (self.sb / "alerts" / "outbox").glob("*.txt"))

    def all_output_text(self, summary: dict) -> str:
        texts = [json.dumps(summary)]
        texts += [p.read_text(encoding="utf-8") for p in (self.sb / "alerts" / "outbox").glob("*.txt")]
        texts += [p.read_text(encoding="utf-8") for p in (self.sb / "logs").glob("*")]
        return "\n".join(texts)

    def test_no_files_sends_no_files_alert(self) -> None:
        summary, code = run_cycle(self.sb)
        self.assertEqual((summary["status"], code), ("NO_FILES", 0))
        self.assertEqual(self.alerts(), ["NO_FILES.txt"])

    def test_full_cycle_loads_stg_and_prod_and_alerts(self) -> None:
        (self.sb / "inbox" / "PATIENT_MEASURE_2026_11_05.txt").write_bytes(FIXTURE.read_bytes())
        summary, code = run_cycle(self.sb)
        self.assertEqual((summary["status"], code), ("SUCCESS", 0))
        self.assertEqual(self.alerts(), ["FILE_RECEIVED.txt", "RUN_COMPLETE.txt"])
        with closing(sqlite3.connect(str(self.sb / "stg.db"))) as c, c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM stg_patient_measure").fetchone(), (40,))
        with closing(sqlite3.connect(str(self.sb / "prod.db"))) as c, c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM patient_measure").fetchone(), (40,))
            self.assertEqual(c.execute("SELECT COUNT(*) FROM stg_patient_measure").fetchone(), (0,))
        self.assertEqual(list((self.sb / "work" / "raw").iterdir()), [])  # work copies cleaned up
        self.assertTrue((self.sb / "inbox" / "PATIENT_MEASURE_2026_11_05.txt").exists())  # source untouched
        self.assertTrue((self.sb / "runs" / "latest.json").exists())

        again, code = run_cycle(self.sb)
        self.assertEqual((again["status"], code), ("NO_FILES", 0))

    def test_no_patient_values_in_summary_alerts_or_logs(self) -> None:
        good = [row(f"SYN90{i:02d}") for i in range(20)]
        bad = row("SYN9999", First_Name=SENTINEL_NAME, DOB="01/02/1980")
        (self.sb / "inbox" / "PATIENT_MEASURE_2026_11_05.txt").write_text(
            MARK + "\n".join([HEADER] + good + [bad]) + "\n", encoding="utf-8"
        )
        summary, _ = run_cycle(self.sb)
        self.assertEqual(
            summary["rejects"],
            [{"file_name": "PATIENT_MEASURE_2026_11_05.txt", "line_no": 23, "reason": "DOB is not a YYYY-MM-DD date"}],
        )
        text = self.all_output_text(summary)
        for value in (SENTINEL_NAME, "01/02/1980", "Testy", "Example", "1980-01-01", "TEST99999"):
            self.assertNotIn(value, text)

    def test_failed_file_sends_run_failed_alert(self) -> None:
        (self.sb / "inbox" / "PATIENT_MEASURE_2026_11_05.txt").write_text(
            MARK + HEADER.replace("Measure_Code", "X") + "\n" + row() + "\n", encoding="utf-8"
        )
        summary, code = run_cycle(self.sb)
        self.assertEqual((summary["status"], code), ("FAILED", 1))
        self.assertIn("RUN_FAILED.txt", self.alerts())

    def test_dry_run_writes_no_databases(self) -> None:
        (self.sb / "inbox" / "PATIENT_MEASURE_2026_11_05.txt").write_bytes(FIXTURE.read_bytes())
        summary, _ = run_cycle(self.sb, dry_run=True)
        self.assertEqual(summary["status"], "DRY_RUN")
        self.assertFalse((self.sb / "prod.db").exists())
        self.assertFalse((self.sb / "stg.db").exists())


class AlertGuardTest(unittest.TestCase):
    def test_rejects_non_whitelisted_field(self) -> None:
        with self.assertRaises(AlertBlocked):
            render("x", {"first_name": "Testy"})

    def test_rejects_ssn_like_text(self) -> None:
        with self.assertRaises(AlertBlocked):
            render("x", {"message": "id " + "123-45-" + "6789"})


class PhiGuardTest(unittest.TestCase):
    def blocked(self, tool: str, **tool_input: str) -> bool:
        return bool(check({"tool_name": tool, "tool_input": tool_input}))

    def test_blocks_reads_of_patient_data(self) -> None:
        self.assertTrue(self.blocked("Read", file_path="C:\\x\\sandbox\\inbox\\PATIENT_MEASURE_2026_11_05.txt"))
        self.assertTrue(self.blocked("Read", file_path="sandbox/work/raw/a.txt"))
        self.assertTrue(self.blocked("Grep", pattern="SYN", path="sandbox/inbox"))
        self.assertTrue(self.blocked("Glob", pattern="sandbox/inbox/*.txt"))
        self.assertTrue(self.blocked("Read", file_path="sandbox/prod.db"))

    def test_blocks_shell_workarounds(self) -> None:
        self.assertTrue(self.blocked("PowerShell", command="Get-Content sandbox\\inbox\\a.txt"))
        self.assertTrue(self.blocked("Bash", command="sqlite3 x 'select * from patient_measure'"))
        self.assertTrue(
            self.blocked("PowerShell", command="python -c \"import sqlite3; sqlite3.connect('sandbox/prod.db')\"")
        )
        self.assertTrue(self.blocked("PowerShell", command="Invoke-Sqlcmd -Query 'select 1'"))
        self.assertTrue(self.blocked("Bash", command="ls \\\\fileserver\\epic_drop"))
        self.assertTrue(self.blocked("Bash", command="python -m etl.eric; type sandbox\\inbox\\a.txt"))

    def test_blocks_path_traversal(self) -> None:
        self.assertTrue(self.blocked("Read", file_path="sandbox/runs/../inbox/a.txt"))
        self.assertTrue(self.blocked("Read", file_path="..\\other\\f.txt"))
        self.assertTrue(self.blocked("Bash", command="type ..\\other\\f.txt"))
        self.assertTrue(self.blocked("Bash", command="cat ../../etc/passwd"))

    def test_allows_pipeline_and_safe_outputs(self) -> None:
        self.assertFalse(self.blocked("Bash", command="python -m etl.eric"))
        self.assertFalse(self.blocked("PowerShell", command="python -m etl.eric --dry-run"))
        self.assertFalse(self.blocked("Read", file_path="sandbox/runs/latest.json"))
        self.assertFalse(self.blocked("Read", file_path="sandbox/alerts/outbox/x-RUN_COMPLETE.txt"))
        self.assertFalse(self.blocked("Edit", file_path="etl/eric.py", old_string="a", new_string="sandbox/stg.db"))


class StrictAgentModeTest(unittest.TestCase):
    """Allow-list guard used for headless Eric runs (ERIC_AGENT_STRICT=1)."""

    def allowed(self, tool: str, **tool_input: str) -> bool:
        return not check_strict({"tool_name": tool, "tool_input": tool_input})

    def test_only_one_command_and_counts_only_reads_are_allowed(self) -> None:
        self.assertTrue(self.allowed("Bash", command="python -m etl.eric"))
        self.assertTrue(self.allowed("PowerShell", command="python -m etl.eric --dry-run"))
        self.assertTrue(self.allowed("Read", file_path="sandbox/runs/latest.json"))
        self.assertTrue(self.allowed("Read", file_path="sandbox/alerts/outbox/x-RUN_COMPLETE.txt"))
        self.assertTrue(self.allowed("Grep", pattern="x", path="sandbox/logs"))
        self.assertTrue(self.allowed("Glob", pattern="sandbox/alerts/outbox/*.txt"))

    def test_everything_else_is_denied(self) -> None:
        self.assertFalse(self.allowed("Bash", command="dir"))
        self.assertFalse(self.allowed("Write", file_path="sandbox/runs/x.json"))
        self.assertFalse(self.allowed("Edit", file_path="etl/eric.py"))
        self.assertFalse(self.allowed("WebFetch", url="http://example.com"))
        self.assertFalse(self.allowed("Read", file_path="etl/pipeline.py"))
        self.assertFalse(self.allowed("Read", file_path="sandbox/runs/../inbox/PATIENT_MEASURE_1.txt"))
        self.assertFalse(self.allowed("Read", file_path=r"C:\Windows\win.ini"))
        self.assertFalse(self.allowed("Grep", pattern="x"))  # no path = whole project
        self.assertFalse(self.allowed("Glob", pattern="**/*.txt"))

    def test_env_switch_turns_strict_mode_on(self) -> None:
        payload = {"tool_name": "Read", "tool_input": {"file_path": "etl/pipeline.py"}}
        with mock.patch.dict(os.environ, {"ERIC_AGENT_STRICT": "1"}):
            self.assertTrue(check(payload))
        with mock.patch.dict(os.environ, {"ERIC_AGENT_STRICT": "0"}):
            self.assertFalse(check(payload))


if __name__ == "__main__":
    unittest.main()
