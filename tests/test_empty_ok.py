"""Tables empty by design (empty_ok in watch/regimes.json): reported as INFO, never as a failure; checked on the real regime file."""

import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from watch import checker  # noqa: E402

EXPECTED_EMPTY = 31  # the 30 confirmed 12/09, plus MDN__DepartmentDim confirmed 12/10


class EmptyOkTest(unittest.TestCase):
    def test_the_recorded_regime_covers_31_tables_from_11_25_on_every_day(self) -> None:
        self.assertEqual(len(checker.empty_ok_for(date(2026, 12, 6))), EXPECTED_EMPTY)
        self.assertEqual(len(checker.empty_ok_for(date(2026, 11, 28))), EXPECTED_EMPTY)  # a Saturday
        self.assertEqual(len(checker.empty_ok_for(date(2026, 12, 25))), EXPECTED_EMPTY)  # a holiday, still covered
        self.assertEqual(checker.empty_ok_for(date(2026, 11, 20)), set())  # before the regime starts

    def test_the_named_tables_are_the_ones_seen_empty_on_12_06(self) -> None:
        names = checker.empty_ok_for(date(2026, 12, 6))
        self.assertIn("MDN__MedicationDim", names)
        self.assertIn("MDN__CLARITY_EAP", names)
        self.assertIn("MDN__DepartmentDim", names)  # confirmed expected empty 12/10
        self.assertNotIn("MDN__PRE_AR_CHG", names)  # short files, not empty: a separate question

    def test_a_regime_with_only_empty_ok_is_valid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "regimes.json"
            p.write_text(
                json.dumps({"regimes": [{"name": "x", "from": "2026-12-01", "empty_ok": ["MDN__A"], "note": "n"}]}),
                encoding="utf-8",
            )
            regimes = checker.load_regimes(p)
            self.assertEqual(regimes[0].empty_ok, ("MDN__A",))
            self.assertEqual(checker.empty_ok_for(date(2026, 12, 2), regimes), {"MDN__A"})

    def test_bad_empty_ok_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "regimes.json"
            for bad in ({"empty_ok": "MDN__A"}, {"empty_ok": [5]}, {"empty_ok": []}):
                entry = {"name": "x", "from": "2026-12-01", "note": "n", **bad}
                p.write_text(json.dumps({"regimes": [entry]}), encoding="utf-8")
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    checker.load_regimes(p)


if __name__ == "__main__":
    unittest.main()
