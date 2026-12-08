"""Holiday calendar (P6): a listed holiday is judged like a weekend in the gate, the silence check and the pace comparison."""

import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_pulse import snap  # noqa: E402
from watch import calendar  # noqa: E402
from watch import checker  # noqa: E402
from watch import pulse as rules  # noqa: E402


class CalendarTest(unittest.TestCase):
    def test_repo_calendar_lists_the_two_proposed_holidays(self) -> None:
        self.assertIn(date(2026, 12, 25), calendar.holidays())
        self.assertIn(date(2027, 1, 1), calendar.holidays())

    def test_weekend_like_is_weekend_or_holiday(self) -> None:
        self.assertTrue(calendar.is_weekend_like(date(2026, 12, 25)))  # a Friday holiday
        self.assertFalse(calendar.is_weekend_like(date(2026, 12, 24)))  # a Thursday
        self.assertTrue(calendar.is_weekend_like(date(2026, 12, 12)))  # a Saturday

    def test_a_custom_calendar_file_is_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "calendar.json"
            p.write_text(json.dumps({"holidays": [{"date": "2026-12-09"}]}), encoding="utf-8")
            self.assertTrue(calendar.is_weekend_like(date(2026, 12, 9), p))

    def test_a_bad_holiday_entry_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "calendar.json"
            p.write_text(json.dumps({"holidays": [{"name": "no date"}]}), encoding="utf-8")
            with self.assertRaises(ValueError):
                calendar._parse(json.loads(p.read_text(encoding="utf-8")))

    def test_checker_pace_treats_a_holiday_as_a_weekend(self) -> None:
        self.assertTrue(checker._same_daytype(date(2026, 12, 25), date(2026, 12, 26)))  # holiday with Saturday
        self.assertFalse(checker._same_daytype(date(2026, 12, 25), date(2026, 12, 24)))  # holiday with Thursday

    def test_gate_thresholds_use_weekend_on_a_holiday(self) -> None:
        # Friday 12/25 at 11:30: the weekday gate would be CRITICAL at 12:00 later, but a holiday uses the weekend
        # thresholds (WARN 11:00, CRITICAL 14:00), so 11:30 is WARN, not CRITICAL.
        s = snap(now="2026-12-25T11:30:00", gate={"mailed_today": []})
        alerts = rules.judge(s, [], {})
        gate = [a for a in alerts if a.process == "GATE"]
        self.assertEqual([a.level for a in gate], [rules.WARN])

    def test_no_silence_alarm_on_a_holiday(self) -> None:
        s = snap(now="2026-12-25T11:00:00", etl={"lines_today": 0, "last_line": None})
        alerts = rules.judge(s, [], {})
        self.assertEqual([a for a in alerts if a.key.startswith("ETL_SILENT")], [])


if __name__ == "__main__":
    unittest.main()
