"""Heartbeat (independent freshness check), the open-days counter, and the missing-outcomes list."""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, List

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_control_room import build_from  # noqa: E402
from tests.test_pulse import snap  # noqa: E402
from tools import control_room, draft_outcome, heartbeat  # noqa: E402
from tools import pulse as run_pulse  # noqa: E402
from watch import mailer  # noqa: E402
from watch import pulse as rules  # noqa: E402
from watch import runbook  # noqa: E402


class HeartbeatTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.board = self.root / "eric_control_room.html"
        self.board.write_text("x", encoding="utf-8")
        self.now = datetime.now()
        self.sent: List[Any] = []
        self.settings = mailer.MailSettings("send", ("a@example.com",), ("DEADMAN",), "cfg")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def age(self, minutes: int) -> None:
        t = (self.now - timedelta(minutes=minutes)).timestamp()
        os.utime(str(self.board), (t, t))

    def test_fresh_stale_and_missing(self) -> None:
        self.age(5)
        self.assertEqual(heartbeat.check(self.board, self.now)[0], "OK")
        self.age(45)
        status, detail = heartbeat.check(self.board, self.now)
        self.assertEqual(status, "STALE")
        self.assertIn("45 minutes", detail)
        self.assertEqual(heartbeat.check(self.root / "nope.html", self.now)[0], "STALE")

    def run_hb(self, settings: Any = None, dry: bool = False) -> int:
        def fake(smtp: Any, rcpt: Any, text: str) -> None:
            self.sent.append(text)

        with redirect_stdout(io.StringIO()):
            return heartbeat.run(self.board, self.root, settings or self.settings, fake, self.now, 30, dry)

    def test_mails_once_per_stale_spell_and_once_on_recovery(self) -> None:
        cfg = self.root / "cfg.json"
        cfg.write_text(json.dumps({"smtp": {"server": "s", "username": "u", "password": "p", "from": "f@example.com"}}))
        self.settings = mailer.MailSettings("send", ("a@example.com",), ("DEADMAN",), str(cfg))
        self.age(60)
        self.assertEqual(self.run_hb(), 1)
        self.assertEqual(len(self.sent), 1)
        self.run_hb()
        self.assertEqual(len(self.sent), 1)  # still stale: not mailed again
        self.age(2)
        self.assertEqual(self.run_hb(), 0)
        self.assertEqual(len(self.sent), 2)  # recovered
        self.run_hb()
        self.assertEqual(len(self.sent), 2)

    def test_dry_run_and_missing_trigger_send_nothing(self) -> None:
        self.age(60)
        self.run_hb(dry=True)
        self.run_hb(settings=mailer.MailSettings("send", ("a@example.com",), ("FAIL",), "cfg"))
        self.assertEqual(self.sent, [])
        self.assertFalse(list((self.root / "sandbox" / "heartbeat").glob("mail/*.eml")))

    def test_output_never_prints_the_folder(self) -> None:
        buf = io.StringIO()
        self.age(60)
        with redirect_stdout(buf):
            heartbeat.run(self.board, self.root, None, lambda *a: None, self.now)
        self.assertIn("eric_control_room.html", buf.getvalue())
        self.assertNotIn(str(self.root), buf.getvalue())

    def test_main_needs_a_board_and_a_sane_limit(self) -> None:
        with redirect_stdout(io.StringIO()):
            self.assertEqual(heartbeat.main([]), 2)
            self.assertEqual(heartbeat.main(["--board", str(self.board), "--limit", "1"]), 2)


def rows(days: List[str], key: str = "BAD_ROWS:2026-12-14:3") -> List[dict]:  # type: ignore[type-arg]
    return [{"now": d + "T09:00:00", "alerts": [key.replace("2026-12-14", d)]} for d in days]


class OpenDaysTest(unittest.TestCase):
    def test_counts_days_in_a_row_including_today(self) -> None:
        hist = rows(["2026-12-10", "2026-12-11", "2026-12-12", "2026-12-13"])
        self.assertEqual(runbook.open_days("BAD_ROWS:2026-12-14:3", hist, "2026-12-14"), (5, "2026-12-10"))

    def test_a_gap_breaks_the_run(self) -> None:
        hist = rows(["2026-12-10", "2026-12-12", "2026-12-13"])
        self.assertEqual(runbook.open_days("BAD_ROWS:2026-12-14:3", hist, "2026-12-14"), (3, "2026-12-12"))

    def test_new_today_is_one_day(self) -> None:
        self.assertEqual(runbook.open_days("BAD_ROWS:2026-12-14:3", [], "2026-12-14"), (1, "2026-12-14"))

    def test_another_problem_does_not_count(self) -> None:
        hist = rows(["2026-12-13"], key="LOCK_STALE:2026-12-13T10:19")
        self.assertEqual(runbook.open_days("BAD_ROWS:2026-12-14:3", hist, "2026-12-14")[0], 1)

    def test_control_room_shows_the_age(self) -> None:
        s = snap()
        s["now"] = "2026-12-14T09:00:00"
        alerts = [rules.Alert("BAD_ROWS:2026-12-14:3", "WARN", "LOADS", "Every row flagged bad", "d", "t")]
        status = rules.process_status(s, alerts)
        hist = rows(["2026-12-11", "2026-12-12", "2026-12-13"])
        notes = runbook.explain_all(runbook.load_runbook(), alerts, hist, "2026-12-14")
        page = control_room.build(s, alerts, status, hist, notes, run_pulse.facts(s), rules.rules_with({}))
        self.assertIn("Open for 4 days in a row (since 12/11)", page)
        self.assertIn("a person should settle this", page)
        self.assertIn(
            "Open:</b> since today", build_from(snap(etl={"failed": [{"ts": "x", "table": "T", "cause": "OTHER"}]}))
        )


class MissingOutcomesTest(unittest.TestCase):
    def test_lists_days_after_the_last_outcome(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "outcomes.jsonl").write_text(
                json.dumps(
                    {
                        "day": "2026-12-07",
                        "recorded_utc": "x",
                        "real_problem": False,
                        "first_notice": None,
                        "real_first_load": None,
                        "touches": 0,
                        "note": "x",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            (p / "days.jsonl").write_text(
                json.dumps({"day": "2026-12-09", "worst": "OK", "first_flag": None, "complete": True}) + "\n",
                encoding="utf-8",
            )
            gaps = draft_outcome.missing_days(p, date(2026, 12, 11))
            self.assertEqual(list(gaps), ["2026-12-08", "2026-12-09", "2026-12-10"])
            self.assertIn("draft_outcome.py --day 2026-12-09", gaps["2026-12-09"])
            self.assertIn("no shadow record", gaps["2026-12-08"])

    def test_nothing_recorded_yet_lists_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(draft_outcome.missing_days(Path(d), date(2026, 12, 11)), {})


if __name__ == "__main__":
    unittest.main()
