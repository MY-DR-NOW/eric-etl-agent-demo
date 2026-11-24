"""A recorded problem day cannot be turned into a no-problem day by accident, and a weekday morning with no file arrival is flagged."""

import dataclasses
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_watch import event  # noqa: E402
from tools import deadman, record_outcome  # noqa: E402
from watch import outcomes  # noqa: E402

TUE = date(2026, 11, 24)
SAT = date(2026, 11, 21)


class OutcomeGuardTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.f = Path(self.tmp.name) / "outcomes.jsonl"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def rec(self, *args: str) -> int:
        return record_outcome.main(["--day", "2026-11-24", "--file", str(self.f), *args])

    def test_problem_day_cannot_become_no_problem_without_a_reason(self) -> None:
        self.assertEqual(self.rec("--problem", "yes", "--note", "Epic did not send"), 0)
        self.assertEqual(self.rec("--problem", "no", "--note", "checked"), 2)
        self.assertTrue(outcomes.latest_by_day(self.f)["2026-11-24"]["real_problem"])

    def test_a_reason_allows_the_change_and_is_kept_in_the_note(self) -> None:
        self.rec("--problem", "yes", "--note", "Epic did not send")
        self.assertEqual(self.rec("--problem", "no", "--replace-reason", "feed owner confirmed a false alarm"), 0)
        e = outcomes.latest_by_day(self.f)["2026-11-24"]
        self.assertFalse(e["real_problem"])
        self.assertIn("CORRECTION: feed owner confirmed a false alarm", e["note"])

    def test_no_problem_can_become_a_problem(self) -> None:
        self.rec("--problem", "no")
        self.assertEqual(self.rec("--problem", "yes"), 0)

    def test_history_stays_in_the_file(self) -> None:
        self.rec("--problem", "yes")
        self.rec("--problem", "no", "--replace-reason", "checked again")
        self.assertEqual(len(self.f.read_text(encoding="utf-8").splitlines()), 2)


class ArrivalsCheckTest(unittest.TestCase):
    def test_weekday_after_nine_with_no_arrival_today_is_a_problem(self) -> None:
        yesterday = [event(date(2026, 11, 23), "16:20", "T001")]
        check = deadman.arrivals_check(yesterday, TUE, datetime(2026, 11, 24, 9, 30))
        self.assertIsNotNone(check)
        self.assertFalse(check[1])

    def test_an_arrival_today_is_ok(self) -> None:
        check = deadman.arrivals_check([event(TUE, "07:30", "T001")], TUE, datetime(2026, 11, 24, 9, 30))
        self.assertTrue(check[1])

    def test_a_sdrive_arrival_counts(self) -> None:
        ev = dataclasses.replace(event(TUE, "07:31", "T001"), stage="SDRIVE")
        self.assertTrue(deadman.arrivals_check([ev], TUE, datetime(2026, 11, 24, 9, 30))[1])

    def test_before_nine_is_not_checked(self) -> None:
        self.assertIsNone(deadman.arrivals_check([], TUE, datetime(2026, 11, 24, 8, 30)))

    def test_weekend_is_not_checked(self) -> None:
        self.assertIsNone(deadman.arrivals_check([], SAT, datetime(2026, 11, 21, 10, 0)))

    def test_thanksgiving_is_not_checked(self) -> None:
        self.assertIsNone(deadman.arrivals_check([], date(2026, 11, 26), datetime(2026, 11, 26, 10, 0)))


if __name__ == "__main__":
    unittest.main()
