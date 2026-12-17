"""Pulse history is read by date, not by row count (a day is 288 runs at one run every 5 minutes), and the refresh card
says whether the afternoon refresh finished today, not only what the latest tick was."""

import json
import re
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_forecast import now_snap  # noqa: E402
from tests.test_pulse import DAY, snap  # noqa: E402
from tools import pulse as run_pulse  # noqa: E402
from tools import pulse_collect  # noqa: E402
from watch import mailer  # noqa: E402

TODAY = date(2026, 12, 14)  # a Monday


def runs(day: date, marks: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """One run every 5 minutes for the whole day, the way the VM writes history now."""
    rows: List[Dict[str, Any]] = []
    for slot in range(0, 1440, 5):
        hh, mm = divmod(slot, 60)
        rows.append(
            {
                "now": f"{day.isoformat()}T{hh:02d}:{mm:02d}:01",
                "alerts": [],
                "new": [],
                "mail": "nothing new to send",
                "marks": marks or {},
            }
        )
    return rows


def write_history(root: Path, rows: List[Dict[str, Any]]) -> Path:
    folder = root / "sandbox" / "pulse"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "history.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return folder


class ReadHistoryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_reads_by_date_not_by_row_count(self) -> None:
        rows: List[Dict[str, Any]] = []
        for back in range(9, -1, -1):  # ten days of 5-minute runs: 2880 rows, far past the old cap of 400
            rows += runs(TODAY - timedelta(days=back))
        folder = write_history(self.root, rows)
        got = run_pulse._read_history(folder, TODAY, 14)
        self.assertEqual(len(got), 10 * 288)
        self.assertEqual(got[0]["now"][:10], (TODAY - timedelta(days=9)).isoformat())

    def test_days_before_the_window_are_left_out(self) -> None:
        rows = [{"now": f"{(TODAY - timedelta(days=back)).isoformat()}T10:00:01"} for back in (29, 28, 3)]
        folder = write_history(self.root, rows)
        got = run_pulse._read_history(folder, TODAY, 28)
        self.assertEqual([r["now"][:10] for r in got], [(TODAY - timedelta(days=28)).isoformat(), "2026-12-11"])

    def test_a_bad_line_is_skipped(self) -> None:
        folder = self.root / "sandbox" / "pulse"
        folder.mkdir(parents=True)
        good = json.dumps({"now": "2026-12-14T08:00:01"})
        (folder / "history.jsonl").write_text("not json\n[1, 2]\n\n" + good + "\n", encoding="utf-8")
        self.assertEqual(run_pulse._read_history(folder, TODAY, 28), [{"now": "2026-12-14T08:00:01"}])

    def test_no_file_gives_no_rows(self) -> None:
        self.assertEqual(run_pulse._read_history(self.root / "nothing", TODAY, 28), [])

    def test_a_large_file_is_read_from_the_end_without_a_cut_line(self) -> None:
        rows = runs(TODAY)
        folder = write_history(self.root, rows)
        with mock.patch.object(run_pulse, "HISTORY_TAIL_BYTES", 4000):
            got = run_pulse._read_history(folder, TODAY, 14)
        self.assertTrue(0 < len(got) < len(rows))
        self.assertEqual(got[-1], rows[-1])


class RefreshCardTest(unittest.TestCase):
    def card(self, **poller: Any) -> str:
        base = {"last_line": DAY + "T10:50:02", "last_result": "WAIT", "failed_loads": []}
        return run_pulse.facts(snap(poller=dict(base, **poller)))["REFRESH"]

    def test_done_with_a_time(self) -> None:
        text = self.card(results_today={"WAIT": 14, "DONE": 1}, last_done=DAY + "T10:15:02")
        self.assertEqual(text, "refresh done today at 10:15; last tick 10:50 (WAIT), failed loads none")

    def test_done_from_an_older_collector_has_no_time(self) -> None:
        text = self.card(results_today={"WAIT": 14, "DONE": 1})
        self.assertEqual(text, "refresh done today; last tick 10:50 (WAIT), failed loads none")

    def test_not_done_yet(self) -> None:
        text = self.card(results_today={"WAIT": 40})
        self.assertEqual(text, "refresh not done yet today; last tick 10:50 (WAIT), failed loads none")


class PollerLastDoneTest(unittest.TestCase):
    def read(self, log: str) -> Dict[str, Any]:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "poller.log").write_text(log, encoding="utf-8")
            (folder / "state.json").write_text("{}", encoding="utf-8")
            return pulse_collect.read_poller(folder, date(2026, 12, 17))

    def test_the_last_done_of_today_is_kept(self) -> None:
        got = self.read(
            "2026-12-16T12:40:02 tick result: DONE\n"
            "2026-12-17T10:10:02 tick result: WAIT\n"
            "2026-12-17T10:15:02 tick result: DONE\n"
            "2026-12-17T10:20:02 tick result: WAIT\n"
        )
        self.assertEqual(got["last_done"], "2026-12-17T10:15:02")
        self.assertEqual(got["results_today"], {"WAIT": 2, "DONE": 1})
        self.assertEqual(got["last_result"], "WAIT")

    def test_a_done_from_yesterday_does_not_count(self) -> None:
        got = self.read("2026-12-16T12:40:02 tick result: DONE\n2026-12-17T10:10:02 tick result: WAIT\n")
        self.assertIsNone(got["last_done"])
        self.assertEqual(got["results_today"], {"WAIT": 1})


class FiveMinuteRunTest(unittest.TestCase):
    """The page and the early warning with history written every 5 minutes, as the VM does now."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.settings = mailer.MailSettings("file", (), ("PULSE",), "")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def page(self) -> str:
        return (self.root / "sandbox" / "pulse" / "control_room.html").read_text(encoding="utf-8")

    def test_early_warning_has_a_usual_time_after_five_weekdays_of_five_minute_runs(self) -> None:
        rows: List[Dict[str, Any]] = []
        for back in range(7, 2, -1):  # Mon 12/07 to Fri 12/11
            rows += runs(TODAY - timedelta(days=back), {"sftp_first": "06:10", "load_first": "07:30"})
        write_history(self.root, rows)
        code = run_pulse.run(self.root, now_snap("2026-12-14T08:20:00", loads=False), self.settings, lambda *a: None)
        self.assertEqual(code, 1)  # the late morning is open
        page = self.page()
        self.assertIn("usual first table load 07:30", page)
        self.assertNotIn("No usual time yet", page)
        self.assertIn("No morning table load yet, behind the usual time", page)

    def test_track_record_and_strip_cover_the_two_weeks(self) -> None:
        rows: List[Dict[str, Any]] = []
        for back in range(10, 0, -1):  # 12/04 to 12/13
            rows += runs(TODAY - timedelta(days=back))
        write_history(self.root, rows)
        run_pulse.run(self.root, now_snap("2026-12-14T08:20:00", loads=True), self.settings, lambda *a: None)
        page = self.page()
        self.assertIn("Track record (last 14 days)", page)
        self.assertRegex(page, r'<div class="tv">2881</div><div class="tl">Checks run')
        self.assertRegex(page, r'<div class="tv">11</div><div class="tl">Days with checks')
        self.assertEqual(
            len(re.findall('title="no checks"', page)), 8 * 3
        )  # 3 empty days (11/30 to 12/03) x 8 processes

    def test_the_card_on_the_page_says_the_refresh_is_done(self) -> None:
        s = now_snap("2026-12-14T10:52:00", loads=True)
        s["poller"] = dict(
            s["poller"],
            last_line="2026-12-14T10:50:02",
            last_result="WAIT",
            results_today={"WAIT": 14, "DONE": 1},
            last_done="2026-12-14T10:15:02",
        )
        run_pulse.run(self.root, s, self.settings, lambda *a: None)
        self.assertIn("refresh done today at 10:15; last tick 10:50 (WAIT)", self.page())


if __name__ == "__main__":
    unittest.main()
