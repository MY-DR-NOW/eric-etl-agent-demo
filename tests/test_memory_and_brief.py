"""Incident memory (seen before) and the morning brief."""

import sys
import unittest
from datetime import date, datetime, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_watch import TABLES, event, make_history  # noqa: E402
from tools import morning_brief  # noqa: E402
from watch import checker, memory  # noqa: E402

START = date(2026, 11, 2)  # Mon; history Mon to Fri
MISSING_DAY = date(2026, 11, 9)  # Mon: T000 and T001 never arrive
TODAY = date(2026, 11, 11)  # Wed: T000 and T001 missing again


def full(day: date, skip=()) -> list:
    return [event(day, "07:30", t) for t in TABLES if t not in skip]


class SeenBeforeTest(unittest.TestCase):
    def setUp(self) -> None:
        evs = make_history(START, 5) + full(MISSING_DAY, ("T000", "T001")) + full(date(2026, 11, 10))
        self.base = evs

    def verdict(self, extra: list) -> tuple:
        days = checker.group_by_day(self.base + extra)
        return days, checker.evaluate(days, TODAY, time(12, 0))

    def test_same_missing_files_name_the_earlier_day_and_its_outcome(self) -> None:
        days, v = self.verdict(full(TODAY, ("T000", "T001")))
        rec = {"2026-11-09": {"real_problem": False, "note": "moved to the night run"}}
        got = memory.seen_before(days, v, rec)
        self.assertEqual([r.day for r in got["MISSING_AT_CUTOFF"]], [MISSING_DAY])
        r = got["MISSING_AT_CUTOFF"][0]
        self.assertEqual(r.shared, ("T000", "T001"))
        text = memory.recall_text(r)
        self.assertIn("Mon 9 Nov", text)
        self.assertIn("recorded as no problem", text)
        self.assertIn("moved to the night run", text)

    def test_different_missing_files_are_not_a_match(self) -> None:
        days, v = self.verdict(full(TODAY, ("T050", "T051")))
        self.assertEqual(memory.seen_before(days, v, {}), {})

    def test_clean_day_has_nothing_to_recall(self) -> None:
        days, v = self.verdict(full(TODAY))
        self.assertEqual(v.verdict, checker.PASS)
        self.assertEqual(memory.seen_before(days, v, {}), {})

    def test_no_outcome_is_said_plainly(self) -> None:
        days, v = self.verdict(full(TODAY, ("T000", "T001")))
        r = memory.seen_before(days, v, {})["MISSING_AT_CUTOFF"][0]
        self.assertIn("no outcome recorded", memory.recall_text(r))


class BriefTest(unittest.TestCase):
    def setUp(self) -> None:
        self.events = make_history(START, 5) + full(MISSING_DAY, ("T000", "T001")) + full(date(2026, 11, 10))

    def test_problem_day_brief_has_problem_memory_proposal_and_todo(self) -> None:
        evs = self.events + full(TODAY, ("T000", "T001"))
        text = morning_brief.build_brief(evs, TODAY, time(12, 0), datetime(2026, 11, 11, 12, 5), {})
        self.assertIn("Problem: Something is wrong now", text)
        self.assertIn("58 of 60 usual files are in.", text)
        self.assertIn("Files missing at 08:00", text)
        self.assertIn("seen before on Mon 9 Nov", text)
        self.assertIn("not carried out", text)
        self.assertIn("What to do: Act now", text)

    def test_clean_day_says_nothing_to_do(self) -> None:
        text = morning_brief.build_brief(self.events + full(TODAY), TODAY, time(8, 0), datetime(2026, 11, 11, 8, 5), {})
        self.assertIn("OK: All usual files are in", text)
        self.assertIn("What to do: Nothing to do.", text)
        self.assertNotIn("Problems:", text)

    def test_time_not_covered_is_not_guessed(self) -> None:
        text = morning_brief.build_brief(self.events + full(TODAY), TODAY, time(12, 0), None, {})
        self.assertIn("Not judged yet", text)
        self.assertNotIn("What to do", text)

    def test_brief_names_only_tables_and_counts(self) -> None:
        evs = self.events + full(TODAY, ("T000",))
        text = morning_brief.build_brief(evs, TODAY, time(12, 0), datetime(2026, 11, 11, 12, 5), {})
        allowed = set(TABLES)
        for word in text.replace(",", " ").replace(":", " ").split():
            if word.startswith("T0") and len(word) == 4:
                self.assertIn(word, allowed)


if __name__ == "__main__":
    unittest.main()
