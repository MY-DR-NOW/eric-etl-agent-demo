"""The Eric today page: built from Eric's own sandbox, never fails on an empty one."""

import json
import sys
import tempfile
import unittest
from datetime import date, datetime, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_watch import line  # noqa: E402
from tools import eric_today  # noqa: E402


class TodayPageTest(unittest.TestCase):
    def test_empty_sandbox_still_builds_a_page(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            html = eric_today.build_page(Path(tmp), date(2026, 11, 16), time(8, 0), datetime(2026, 11, 16, 9, 0))
            self.assertIn("No audit copy yet", html)
            self.assertIn("Dead-man check", html)
            self.assertNotIn("<script", html)

    def test_page_shows_brief_checks_and_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sandbox" / "audit_copy").mkdir(parents=True)
            (root / "sandbox" / "shadow").mkdir(parents=True)
            copy = root / "sandbox" / "audit_copy" / "events_20261116_091300.jsonl"
            copy.write_text(json.dumps(line("2026-11-16 14:30:00", "T<b>X")) + "\n", encoding="utf-8")
            rec = {
                "day": "2026-11-15",
                "worst": "PASS",
                "first_flag": None,
                "results": [],
                "proposals": 0,
                "reports": {},
                "complete": True,
                "unjudged": [],
            }
            (root / "sandbox" / "shadow" / "days.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
            html = eric_today.build_page(root, date(2026, 11, 16), time(8, 0), datetime(2026, 11, 16, 9, 0))
            self.assertIn("Eric today", html)
            self.assertIn("Sun 15 Nov 2026", html)
            self.assertIn("audit copy", html)
            self.assertNotIn("<b>X", html)  # names are escaped


if __name__ == "__main__":
    unittest.main()
