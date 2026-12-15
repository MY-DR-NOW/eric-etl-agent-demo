"""A signed management decision can open the patient-values gate in place of a BAA reference. An unsigned or missing decision can not."""

import tempfile
import unittest
from pathlib import Path

from watch import ask_model


class SignedDecisionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.decisions = self.root / "decisions"
        self.decisions.mkdir()
        self.approval = self.root / "mai-approval.txt"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def approve_with(self, line: str) -> None:
        self.approval.write_text("APPROVED 2026-12-20\n" + line + "\n", encoding="utf-8")

    def note(self, name: str, text: str) -> None:
        (self.decisions / (name + ".md")).write_text(text, encoding="utf-8")

    def test_a_signed_decision_opens_the_gate(self) -> None:
        self.note("phi-x", "Approved by: Test Person\nDate signed: 2026-12-16\n")
        self.approve_with("PHI: APPROVED DECISION phi-x")
        self.assertTrue(ask_model.phi_approved(self.approval, self.decisions))

    def test_an_unsigned_decision_does_not_open_the_gate(self) -> None:
        self.note("phi-x", "Approved by:\nDate signed:\n")
        self.approve_with("PHI: APPROVED DECISION phi-x")
        self.assertFalse(ask_model.phi_approved(self.approval, self.decisions))

    def test_a_signed_by_line_without_a_date_does_not_open_the_gate(self) -> None:
        self.note("phi-x", "Approved by: Test Person\nDate signed:\n")
        self.approve_with("PHI: APPROVED DECISION phi-x")
        self.assertFalse(ask_model.phi_approved(self.approval, self.decisions))

    def test_a_missing_decision_file_does_not_open_the_gate(self) -> None:
        self.approve_with("PHI: APPROVED DECISION phi-missing")
        self.assertFalse(ask_model.phi_approved(self.approval, self.decisions))

    def test_an_id_with_a_path_is_refused(self) -> None:
        self.note("phi-x", "Approved by: Test Person\nDate signed: 2026-12-16\n")
        self.approve_with("PHI: APPROVED DECISION ../decisions/phi-x")
        self.assertFalse(ask_model.phi_approved(self.approval, self.decisions))

    def test_the_baa_line_still_works(self) -> None:
        self.approve_with("PHI: APPROVED BAA ref-0001")
        self.assertTrue(ask_model.phi_approved(self.approval, self.decisions))


if __name__ == "__main__":
    unittest.main()
