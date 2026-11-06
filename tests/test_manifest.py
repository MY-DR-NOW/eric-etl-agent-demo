"""The approved-sources list is reviewed and verified. All data is synthetic."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import List

from tools.approve_source import approve
from tools.verify_manifest import verify
from tests.test_pipeline import HEADER, row

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "fake_patient_records_40.txt"


class VerifyManifestTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.data = self.base / "data"
        self.data.mkdir()
        self.manifest = self.base / "approved_sources.json"
        shutil.copyfile(str(FIXTURE), str(self.data / FIXTURE.name))
        approve(self.data / FIXTURE.name, self.manifest, note="golden file")

    def problems(self) -> List[str]:
        return verify(self.manifest, [self.data])

    def rewrite(self, **changes: object) -> None:
        data = json.loads(self.manifest.read_text(encoding="utf-8"))
        data["files"][0].update(changes)
        self.manifest.write_text(json.dumps(data), encoding="utf-8")

    def test_the_real_committed_list_is_sound(self) -> None:
        self.assertEqual(
            verify(ROOT / "approved_sources.json", [ROOT / "synthetic_data", ROOT / "tests" / "fixtures"]), []
        )

    def test_git_keeps_approved_data_files_byte_for_byte(self) -> None:
        # Fingerprints are over raw bytes; a line-ending rewrite by git would break every approval on other machines.
        attrs = (ROOT / ".gitattributes").read_text(encoding="utf-8")
        self.assertIn("synthetic_data/*.txt -text", attrs)
        self.assertIn("tests/fixtures/*.txt -text", attrs)

    def test_a_sound_list_has_no_problems(self) -> None:
        self.assertEqual(self.problems(), [])

    def test_entry_without_a_reviewable_file_is_a_problem(self) -> None:
        (self.data / FIXTURE.name).unlink()
        self.assertTrue(any("no matching file" in p for p in self.problems()))

    def test_edited_file_no_longer_matches_its_approval(self) -> None:
        (self.data / FIXTURE.name).write_text(FIXTURE.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        problems = self.problems()
        self.assertTrue(any("no matching file" in p for p in problems))
        self.assertTrue(any("not on the approved list" in p for p in problems))

    def test_file_that_is_not_synthetic_cannot_stay_approved(self) -> None:
        bad = self.data / "bad.txt"
        bad.write_text("# SYNTHETIC TEST DATA ONLY\n" + HEADER + "\n" + row(pid="A7731942") + "\n", encoding="utf-8")
        approve(bad, self.manifest, note="forced", verify=False)
        self.assertTrue(any("synthetic-data gate" in p for p in self.problems()))

    def test_unapproved_file_in_the_data_folder_is_a_problem(self) -> None:
        (self.data / "extra.txt").write_text(
            "# SYNTHETIC TEST DATA ONLY\n" + HEADER + "\n" + row() + "\n", encoding="utf-8"
        )
        self.assertTrue(any("extra.txt" in p for p in self.problems()))

    def test_temporary_demo_approval_must_not_be_committed(self) -> None:
        self.rewrite(note="demo scenario: normal")
        self.assertTrue(any("temporary demo approval" in p for p in self.problems()))

    def test_empty_note_malformed_hash_and_empty_list_are_problems(self) -> None:
        self.rewrite(note="  ")
        self.assertTrue(any("note" in p for p in self.problems()))
        self.rewrite(note="ok", sha256="XYZ")
        self.assertTrue(any("malformed sha256" in p for p in self.problems()))
        self.manifest.write_text('{"version": 1, "files": []}', encoding="utf-8")
        self.assertTrue(any("empty" in p for p in self.problems()))

    def test_name_must_match_the_file(self) -> None:
        self.rewrite(name="something_else.txt")
        self.assertTrue(any("name does not match" in p for p in self.problems()))

    def test_unreadable_list_is_a_problem_not_a_crash(self) -> None:
        self.manifest.write_text("not json", encoding="utf-8")
        self.assertTrue(self.problems())
        self.manifest.unlink()
        self.assertTrue(self.problems())


if __name__ == "__main__":
    unittest.main()
