"""ETL drill (P2): every scenario runs through the real pulse code, is marked DRILL, and never touches the real sandbox/pulse."""

import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from typing import List

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import drill  # noqa: E402

TODAY = date(2026, 12, 10)


class DrillTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "sandbox" / "drill"
        self.sent: List[str] = []

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_one(self, name: str) -> str:
        drill.run_drill(name, self.root, TODAY, lambda smtp, to, text: self.sent.append(text))
        return (self.root / "sandbox" / "pulse" / "board.html").read_text(encoding="utf-8")

    def open_keys(self) -> List[str]:
        import json

        latest = json.loads((self.root / "sandbox" / "pulse" / "latest.json").read_text(encoding="utf-8"))
        return [a["key"].split(":")[0] for a in latest["alerts"]]

    def test_every_scenario_runs_and_gives_the_expected_alert(self) -> None:
        for name, (_, _, expected) in drill.SCENARIOS.items():
            with self.subTest(name=name):
                self.run_one(name)
                keys = self.open_keys()
                if expected:
                    self.assertIn(expected, keys)
                else:
                    self.assertEqual(keys, [])

    def test_dates_move_to_today_and_times_stay(self) -> None:
        snap = drill.load_snapshot("request_limit", TODAY)
        self.assertTrue(snap["now"].startswith("2026-12-10T12:40"))
        self.assertEqual(snap["etl"]["failed"][0]["table"], "MDN__DEMO_LIMIT")
        self.assertTrue(snap["etl"]["failed"][0]["ts"].startswith("2026-12-10 07:52"))

    def test_every_drill_output_is_marked(self) -> None:
        page = self.run_one("request_limit")
        self.assertIn("DRILL: practice alert, nothing is wrong", page)
        mails = list((self.root / "sandbox" / "mail").glob("*.eml"))
        self.assertEqual(len(mails), 1)
        mail = mails[0].read_text(encoding="utf-8", errors="replace")
        self.assertIn("[DRILL]", mail)
        self.assertIn("PRACTICE ALERT (drill)", mail)

    def test_the_alert_is_new_on_every_run(self) -> None:
        self.run_one("bad_rows")
        self.assertIn("BAD_ROWS", self.open_keys())
        self.assertEqual(len(list((self.root / "sandbox" / "mail").glob("*.eml"))), 1)
        self.run_one("bad_rows")  # state was cleared, so the same problem is new again
        self.assertEqual(len(list((self.root / "sandbox" / "mail").glob("*.eml"))), 1)
        self.assertIn("BAD_ROWS", self.open_keys())

    def test_real_pulse_state_is_never_touched(self) -> None:
        base = Path(self.tmp.name)
        real = base / "real_pulse"
        real.mkdir()
        (real / "state.json").write_text('{"mailed": {}}', encoding="utf-8")
        (real / "history.jsonl").write_text('{"now": "2026-12-01T10:00:00"}\n', encoding="utf-8")
        before = {p.name: p.read_bytes() for p in real.iterdir()}
        self.run_one("lock_stale")
        after = {p.name: p.read_bytes() for p in real.iterdir()}
        self.assertEqual(before, after)
        self.assertFalse((self.root / "sandbox" / "pulse").resolve() == real.resolve())

    def test_guard_refuses_other_folders(self) -> None:
        with self.assertRaises(ValueError):
            drill.check_root(Path(self.tmp.name) / "elsewhere")
        with self.assertRaises(ValueError):
            drill.check_root(Path(self.tmp.name) / "sandbox" / "pulse")
        with self.assertRaises(ValueError):
            drill.run_drill("all_ok", Path(self.tmp.name) / "sandbox" / "pulse", TODAY)

    def test_the_real_drill_folder_is_allowed(self) -> None:
        self.assertEqual(drill.check_root(drill.DRILL_ROOT), drill.DRILL_ROOT.resolve())

    def test_unknown_scenario_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            drill.load_snapshot("no_such_thing", TODAY)

    def test_list_and_bad_name_from_the_command_line(self) -> None:
        self.assertEqual(drill.main(["--list"]), 0)
        self.assertEqual(drill.main(["--scenario", "no_such_thing"]), 2)


class DrillApprovalsTest(unittest.TestCase):
    """The drill queues its proposals for the approvals page, always as DEMO, and starts the queue empty each time."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "sandbox" / "drill"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_one(self, name: str) -> None:
        drill.run_drill(name, self.root, TODAY, lambda smtp, to, text: None)

    def test_a_drill_queues_demo_proposals_even_if_the_machine_targets_prod(self) -> None:
        import os
        from datetime import datetime
        from unittest import mock

        from watch import approval_queue

        with mock.patch.dict(os.environ, {"ERIC_TARGET_ENV": "PROD"}):
            self.run_one("reload_certain")
            self.run_one("reload_certain")  # a second run clears the first one's queue
        now = datetime(2026, 12, 10, 13, 0)
        found = approval_queue.entries(self.root, now)
        self.assertEqual(sorted(e.action for e in found), ["OPEN_TRACKER_ROW", "REGISTRY_RESET"])
        self.assertEqual({e.env for e in found}, {approval_queue.DEMO})
        reload_entry = [e for e in found if e.action == "REGISTRY_RESET"][0]
        self.assertTrue(reload_entry.certain)
        self.assertEqual(reload_entry.status, approval_queue.PENDING)


if __name__ == "__main__":
    unittest.main()
