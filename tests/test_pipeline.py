"""Pipeline tests. All data is synthetic."""

from __future__ import annotations

import logging
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from typing import List

from etl.pipeline import COLUMNS, Config, main, run_pipeline

FIXTURES = Path(__file__).parent / "fixtures"
HEADER = "|".join(COLUMNS)
SENTINEL_NAME = "Zzyzxsentinel"  # must never appear in logs or reject reasons


def row(pid: str = "SYN9001", measure: str = "AWV", as_of: str = "2026-11-05", **overrides: str) -> str:
    rec = {
        "Patient_ID": pid,
        "MRN": "TEST9" + pid[-4:],
        "First_Name": "Testy",
        "Last_Name": "Example",
        "DOB": "1980-01-01",
        "Age": "46",
        "Sex": "F",
        "Payer": "Synthetic Health Plan A",
        "Line_Of_Business": "Commercial",
        "Measure_Code": measure,
        "Measure_Name": "Annual Wellness Visit",
        "Is_Eligible": "1",
        "Epic_Status": "Open",
        "Payer_Status": "Open",
        "Is_Compliant": "0",
        "Is_Open": "1",
        "Last_Visit_Date": "2026-10-01",
        "Provider_ID": "PROV001",
        "Department_ID": "DEPT001",
        "As_Of_Date": as_of,
    }
    rec.update(overrides)
    return "|".join(rec[c] for c in COLUMNS)


class PipelineTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.inbox = self.tmp / "inbox"
        self.inbox.mkdir()
        self.db = self.tmp / "etl.db"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, name: str, lines: List[str], header: str = HEADER) -> Path:
        path = self.inbox / name
        path.write_text("# SYNTHETIC TEST DATA\n" + "\n".join([header] + lines) + "\n", encoding="utf-8")
        return path

    def run_etl(self, **kw: object):  # type: ignore[no-untyped-def]
        return run_pipeline(Config(self.inbox, self.db, **kw))  # type: ignore[arg-type]

    def query(self, sql: str) -> list:
        with closing(sqlite3.connect(str(self.db))) as conn, conn:
            return conn.execute(sql).fetchall()

    def test_loads_valid_rows(self) -> None:
        self.write("a.txt", [row("SYN9001"), row("SYN9002"), row("SYN9003")])
        summary = self.run_etl()
        self.assertEqual(summary.status, "SUCCESS")
        self.assertEqual(summary.results[0].rows_inserted, 3)
        self.assertEqual(self.query("SELECT COUNT(*) FROM patient_measure"), [(3,)])
        self.assertEqual(self.query("SELECT COUNT(*) FROM stg_patient_measure"), [(0,)])
        self.assertEqual(self.query("SELECT Age, Is_Open FROM patient_measure LIMIT 1"), [(46, 1)])

    def test_rerun_same_file_is_skipped(self) -> None:
        self.write("a.txt", [row()])
        self.run_etl()
        second = self.run_etl()
        self.assertEqual(second.results[0].status, "SKIPPED")
        self.assertEqual(self.query("SELECT COUNT(*) FROM patient_measure"), [(1,)])

    def test_newer_file_updates_and_older_never_overwrites(self) -> None:
        self.write("a.txt", [row(as_of="2026-11-05", Epic_Status="Open")])
        self.run_etl()
        self.write("b.txt", [row(as_of="2026-11-06", Epic_Status="Closed")])
        r = self.run_etl().results
        self.assertEqual([x.rows_updated for x in r if x.file_name == "b.txt"], [1])
        self.write("c.txt", [row(as_of="2026-10-01", Epic_Status="Stale")])
        self.run_etl()
        self.assertEqual(self.query("SELECT Epic_Status, As_Of_Date FROM patient_measure"), [("Closed", "2026-11-06")])

    def test_bad_rows_rejected_without_logging_values(self) -> None:
        good = [row(f"SYN90{i:02d}") for i in range(20)]
        bad = row("SYN9999", First_Name=SENTINEL_NAME, DOB="01/02/1980")
        self.write("a.txt", good + [bad])
        with self.assertLogs("etl", level=logging.INFO) as logs:
            summary = self.run_etl()
        self.assertEqual(summary.status, "SUCCESS")
        self.assertEqual(summary.results[0].bad_rows, 1)
        reasons = self.query("SELECT line_no, reason FROM etl_rejected_row")
        self.assertEqual(reasons, [(23, "DOB is not a YYYY-MM-DD date")])
        self.assertNotIn(SENTINEL_NAME, "\n".join(logs.output))
        self.assertNotIn("01/02/1980", "\n".join(logs.output))

    def test_bad_row_threshold_blocks_whole_file(self) -> None:
        self.write("a.txt", [row("SYN9001"), row("SYN9002", Is_Open="maybe")])
        summary = self.run_etl(bad_row_threshold=0.10)
        self.assertEqual(summary.status, "FAILED")
        self.assertEqual(summary.exit_code, 1)
        self.assertEqual(self.query("SELECT COUNT(*) FROM patient_measure"), [(0,)])

    def test_header_mismatch_fails_with_nonzero_exit(self) -> None:
        self.write("a.txt", [row()], header=HEADER.replace("MRN", "MRN_X"))
        code = main(["--source-dir", str(self.inbox), "--db", str(self.db)])
        self.assertEqual(code, 1)
        self.assertEqual(
            self.query("SELECT status, message FROM etl_audit_log"),
            [("FAILED", "header does not match expected columns")],
        )

    def test_trailing_delimiter_is_accepted(self) -> None:
        self.write("a.txt", [row() + "|"], header=HEADER + "|")
        self.assertEqual(self.run_etl().status, "SUCCESS")

    def test_dry_run_writes_nothing(self) -> None:
        self.write("a.txt", [row()])
        summary = self.run_etl(dry_run=True)
        self.assertEqual(summary.status, "DRY_RUN")
        self.assertFalse(self.db.exists())

    def test_missing_source_dir_returns_2(self) -> None:
        self.assertEqual(main(["--source-dir", str(self.tmp / "nope"), "--db", str(self.db)]), 2)

    def test_sample_40_patient_file(self) -> None:
        (self.inbox / "sample.txt").write_bytes((FIXTURES / "fake_patient_records_40.txt").read_bytes())
        summary = self.run_etl()
        self.assertEqual(summary.status, "SUCCESS")
        self.assertEqual((summary.results[0].source_rows, summary.results[0].bad_rows), (40, 0))
        self.assertEqual(self.query("SELECT COUNT(*) FROM patient_measure"), [(40,)])


if __name__ == "__main__":
    unittest.main()
