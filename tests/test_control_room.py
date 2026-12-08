"""ERIC Control Room (P4): builds from every fixture, shows every process, makes no outside requests, escapes text, and never fails the run."""

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_pulse import DAY, snap  # noqa: E402
from tools import control_room  # noqa: E402
from tools import pulse as run_pulse  # noqa: E402
from watch import mailer  # noqa: E402
from watch import pulse as rules  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "pulse"


def build_from(s: Dict[str, Any], history: List[Dict[str, Any]] = None, drill: bool = False) -> str:
    alerts = rules.judge(s, [], {})
    status = rules.process_status(s, alerts)
    facts = run_pulse.facts(s)
    return control_room.build(s, alerts, status, history or [], {}, facts, rules.rules_with({}), drill=drill)


class ControlRoomTest(unittest.TestCase):
    def test_builds_from_every_fixture_and_shows_every_process(self) -> None:
        for path in sorted(FIXTURES.glob("*.json")):
            with self.subTest(fixture=path.name):
                page = build_from(json.loads(path.read_text(encoding="utf-8")))
                self.assertTrue(page.startswith("<!DOCTYPE html>"))
                for _, name in rules.PROCESSES:
                    self.assertIn(name, page)
                for _, name in control_room.PROCESSES:
                    self.assertIn(name, page)

    def test_no_scripts_and_no_outside_requests(self) -> None:
        page = build_from(snap())
        self.assertNotIn("<script", page.lower())
        self.assertNotIn('src="http', page)
        self.assertNotIn('href="http', page)
        self.assertNotIn("@import", page)

    def test_text_is_escaped(self) -> None:
        s = snap(etl={"failed": [{"ts": DAY + " 07:52:10", "table": "<script>x</script>", "cause": "OTHER"}]})
        page = build_from(s)
        self.assertNotIn("<script>x</script>", page)
        self.assertIn("&lt;script&gt;", page)

    def test_empty_history_still_builds_with_every_day_marked_no_checks(self) -> None:
        page = build_from(snap(), history=[])
        self.assertIn("no checks", page)
        self.assertIn("Checks run", page)

    def test_drill_banner(self) -> None:
        self.assertIn("DRILL: practice alert", build_from(snap(), drill=True))
        self.assertNotIn("DRILL: practice alert", build_from(snap(), drill=False))

    def test_two_weeks_of_history_builds_fast(self) -> None:
        history = []
        for day in range(1, 15):
            for slot in range(96):
                hh, mm = divmod(slot * 15, 60)
                history.append(
                    {
                        "now": f"2026-11-{day:02d}T{hh:02d}:{mm:02d}:00",
                        "worst": "OK",
                        "status": {code: "OK" for code, _ in rules.PROCESSES},
                        "alerts": [],
                        "new": [],
                        "mail": "nothing new to send",
                    }
                )
        start = time.time()
        page = build_from(snap(), history=history)
        self.assertLess(time.time() - start, 1.0)
        self.assertIn("Checks run", page)

    def test_the_run_writes_the_page_and_publishes_a_copy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            share = root / "share"
            share.mkdir()
            settings = mailer.MailSettings("file", (), ("PULSE",), "")
            run_pulse.run(root, snap(), settings, lambda *a: None, share)
            self.assertTrue((root / "sandbox" / "pulse" / "control_room.html").exists())
            self.assertTrue((share / "eric_control_room.html").exists())

    def test_a_failing_control_room_does_not_fail_the_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = mailer.MailSettings("file", (), ("PULSE",), "")
            with mock.patch("tools.control_room.build", side_effect=RuntimeError("boom")):
                code = run_pulse.run(root, snap(), settings, lambda *a: None)
            self.assertEqual(code, 0)
            self.assertTrue((root / "sandbox" / "pulse" / "board.html").exists())
            self.assertFalse((root / "sandbox" / "pulse" / "control_room.html").exists())


if __name__ == "__main__":
    unittest.main()
