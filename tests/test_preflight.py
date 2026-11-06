"""Pre-demo checklist logic. All data is synthetic."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools.approve_source import approve
from tools.preflight import check_manifest, check_unapproved_files

FIXTURE = Path(__file__).parent / "fixtures" / "fake_patient_records_40.txt"


class PreflightTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.data = self.base / "data"
        self.data.mkdir()
        self.manifest = self.base / "approved_sources.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_missing_manifest_fails(self) -> None:
        self.assertEqual(check_manifest(self.manifest, [self.data])[0], "FAIL")

    def test_approved_present_file_passes(self) -> None:
        f = self.data / "a.txt"
        f.write_bytes(FIXTURE.read_bytes())
        approve(f, self.manifest, note="permanent")
        self.assertEqual(check_manifest(self.manifest, [self.data])[0], "PASS")
        self.assertEqual(check_unapproved_files(self.manifest, [self.data])[0], "PASS")

    def test_edited_file_after_approval_fails(self) -> None:
        f = self.data / "a.txt"
        f.write_bytes(FIXTURE.read_bytes())
        approve(f, self.manifest, note="permanent")
        f.write_text(f.read_text(encoding="utf-8") + "# extra\n", encoding="utf-8")
        self.assertEqual(check_manifest(self.manifest, [self.data])[0], "FAIL")
        self.assertEqual(check_unapproved_files(self.manifest, [self.data])[0], "WARN")


if __name__ == "__main__":
    unittest.main()
