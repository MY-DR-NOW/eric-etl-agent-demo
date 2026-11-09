"""Shadow-mode comparison tool. Offline parts run everywhere; the DEV part runs only when ERIC_SQL_SERVER and
ERIC_SQL_DATABASE are set (one Entra sign-in, scratch schema dropped afterwards). All data is synthetic."""

from __future__ import annotations

import os
import tempfile
import unittest
import uuid
from pathlib import Path

from etl import sqlserver
from etl.guardrails import load_approvals
from etl.pipeline import COLUMNS, FileResult, RunSummary
from tools import sandbox_drop, shadow_compare
from tools.shadow_compare import compare_rows, compare_runs, gate_files

SERVER = os.environ.get("ERIC_SQL_SERVER", "")
DATABASE = os.environ.get("ERIC_SQL_DATABASE", "")


def _row(pid: str, measure: str = "M1", status: str = "Open") -> tuple:
    vals = {c: "x" for c in COLUMNS}
    vals.update(Patient_ID=pid, Measure_Code=measure, Epic_Status=status)
    return tuple(vals[c] for c in COLUMNS)


class CompareTest(unittest.TestCase):
    def test_identical_rows(self) -> None:
        r = compare_rows([_row("SYN1"), _row("SYN2")], [_row("SYN2"), _row("SYN1")])
        self.assertEqual((r["only_in_sqlite"], r["only_in_sqlserver"], r["different_values"]), (0, 0, 0))

    def test_missing_and_different_rows_are_counted(self) -> None:
        r = compare_rows([_row("SYN1"), _row("SYN2")], [_row("SYN1", status="Closed"), _row("SYN3")])
        self.assertEqual((r["only_in_sqlite"], r["only_in_sqlserver"], r["different_values"]), (1, 1, 1))

    def test_ids_that_differ_only_by_case_are_different_keys(self) -> None:
        r = compare_rows([_row("syn1")], [_row("SYN1")])
        self.assertEqual((r["only_in_sqlite"], r["only_in_sqlserver"]), (1, 1))

    def test_report_holds_counts_not_values(self) -> None:
        text = str(compare_rows([_row("SYN1")], [_row("SYN2")]))
        self.assertNotIn("SYN", text)

    def test_run_comparison_flags_a_changed_count(self) -> None:
        a = RunSummary(1, "SUCCESS", [FileResult("PATIENT_MEASURE_a.txt", "SUCCESS", 40, 0, 40, 0)])
        b = RunSummary(1, "SUCCESS", [FileResult("PATIENT_MEASURE_a.txt", "SUCCESS", 40, 0, 39, 0)])
        self.assertEqual(compare_runs(a, a)["files_that_differ"], [])
        self.assertEqual(compare_runs(a, b)["files_that_differ"], ["PATIENT_MEASURE_a.txt"])


class GateTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.sandbox = self.root / "sandbox"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def approvals(self) -> dict:
        return load_approvals(self.root / "approved_sources.json")

    def test_an_approved_synthetic_file_passes(self) -> None:
        sandbox_drop.drop(self.sandbox, "normal", "2026-11-09")
        files, refused = gate_files(self.sandbox / "inbox", self.approvals())
        self.assertEqual((len(files), refused), (1, []))

    def test_an_unapproved_file_is_refused(self) -> None:
        sandbox_drop.drop(self.sandbox, "tampered", "2026-11-09")
        files, refused = gate_files(self.sandbox / "inbox", self.approvals())
        self.assertEqual(files, [])
        self.assertIn("approved", refused[0][1])

    def test_a_file_that_does_not_look_synthetic_is_refused(self) -> None:
        sandbox_drop.drop(self.sandbox, "not_synthetic", "2026-11-09")
        files, refused = gate_files(self.sandbox / "inbox", self.approvals())
        self.assertEqual(files, [])
        self.assertIn("synthetic", refused[0][1])

    def test_a_stray_file_is_refused(self) -> None:
        sandbox_drop.drop(self.sandbox, "stray_file", "2026-11-09")
        files, refused = gate_files(self.sandbox / "inbox", self.approvals())
        self.assertEqual(files, [])
        self.assertEqual(len(refused), 1)

    def test_a_schema_that_is_not_scratch_is_refused_before_connecting(self) -> None:
        self.assertEqual(shadow_compare.main(["--server", "s", "--database", "d", "--schema", "dbo"]), 2)


@unittest.skipUnless(SERVER and DATABASE, "set ERIC_SQL_SERVER and ERIC_SQL_DATABASE to run the DEV test")
class DevShadowTest(unittest.TestCase):
    def test_same_files_give_identical_results_on_dev(self) -> None:
        schema = "eric_t" + uuid.uuid4().hex[:8]
        with tempfile.TemporaryDirectory() as tmp:
            sb = Path(tmp) / "sandbox"
            sandbox_drop.drop(sb, "normal", "2026-11-09")
            sandbox_drop.drop(sb, "changes", "2026-11-10")
            files, refused = gate_files(sb / "inbox", load_approvals(Path(tmp) / "approved_sources.json"))
            self.assertEqual(refused, [])
            conn = sqlserver.connect_interactive(SERVER, DATABASE)
            try:
                report = shadow_compare.shadow_compare(conn, schema, files)
            finally:
                sqlserver.drop_schema(conn, schema)
                conn.close()
        self.assertTrue(report["identical"], report)


if __name__ == "__main__":
    unittest.main()
