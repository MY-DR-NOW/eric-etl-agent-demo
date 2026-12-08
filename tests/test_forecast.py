"""ETL Pulse early warning (P5): usual times from recent days, BEHIND only when the morning is late, weekend against weekend."""

import sys
import unittest
from datetime import date
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_pulse import snap  # noqa: E402
from watch import forecast  # noqa: E402
from watch import pulse as rules  # noqa: E402

MON = date(2026, 12, 7)  # a Monday
SAT = date(2026, 12, 12)


def days(start: date, count: int, load: str, sftp: str = "06:10", weekend: bool = False) -> List[Dict[str, Any]]:
    """Synthetic history rows, one per earlier day of the same type. Weekend means Sat or Sun only."""
    rows: List[Dict[str, Any]] = []
    d = start
    while len(rows) < count:
        d = date.fromordinal(d.toordinal() - 1)
        if (d.weekday() >= 5) != weekend:
            continue
        rows.append(
            {"now": f"{d.isoformat()}T10:00:00", "marks": {"sftp_first": sftp, "load_first": load}, "alerts": []}
        )
    return rows


def now_snap(now: str, loads: bool = False, sftp: bool = True) -> Dict[str, Any]:
    day = now[:10]
    base = snap(now=now)
    base["etl"]["loaded"] = [{"ts": f"{day} 07:31:00", "table": "MDN__DEMO_A"}] if loads else []
    base["sftp"]["runs_today"] = (
        [{"name": "daily_sftp_20261207_061503.log", "mtime": f"{day}T06:12:00", "completed": True, "downloaded": 9}]
        if sftp
        else []
    )
    return base


class ForecastTest(unittest.TestCase):
    def test_no_estimate_with_fewer_than_five_similar_days(self) -> None:
        self.assertIsNone(forecast.usual(days(MON, 4, "07:30"), MON, "load_first"))
        self.assertIsNone(forecast.usual([], MON, "load_first"))

    def test_median_and_late_from_similar_days(self) -> None:
        rows = days(MON, 9, "07:30")
        rows[0]["marks"]["load_first"] = "07:50"
        median, late = forecast.usual(rows, MON, "load_first")  # type: ignore[misc]
        self.assertEqual(forecast.min_to_hm(median), "07:30")
        self.assertEqual(forecast.min_to_hm(late), "07:50")

    def test_weekend_is_compared_with_weekend_only(self) -> None:
        weekday_rows = days(SAT, 10, "07:30")  # weekday history, asked about a Saturday
        self.assertIsNone(forecast.usual(weekday_rows, SAT, "load_first"))

    def test_marks_read_first_download_and_first_load_of_today(self) -> None:
        s = now_snap("2026-12-07T08:20:00", loads=True)
        s["etl"]["loaded"] += [{"ts": "2026-12-07 07:25:00", "table": "MDN__DEMO_B"}]
        m = forecast.marks(s)
        self.assertEqual(m["sftp_first"], "06:12")
        self.assertEqual(m["load_first"], "07:25")
        self.assertIsNone(forecast.marks(now_snap("2026-12-07T08:20:00", loads=False, sftp=False))["sftp_first"])

    def test_on_time_morning_gives_no_warning(self) -> None:
        history = days(MON, 9, "07:30")
        s = now_snap("2026-12-07T08:20:00", loads=True)  # the first table load came at 07:31
        alerts = rules.judge(s, [], {}, history)
        self.assertEqual([a for a in alerts if a.key.startswith("BEHIND")], [])

    def test_late_morning_warns_at_the_right_check(self) -> None:
        history = days(MON, 9, "07:30")
        at_0745 = rules.judge(now_snap("2026-12-07T07:45:00", loads=False), [], {}, history)
        self.assertEqual([a for a in at_0745 if a.key.startswith("BEHIND:load_first")], [])
        at_0820 = rules.judge(now_snap("2026-12-07T08:20:00", loads=False), [], {}, history)
        behind = [a for a in at_0820 if a.key.startswith("BEHIND:load_first")]
        self.assertEqual(len(behind), 1)
        self.assertEqual(behind[0].level, rules.WARN)
        self.assertIn("Usual first table load 07:30", behind[0].detail)

    def test_no_early_warning_without_history_and_none_in_judge_by_default(self) -> None:
        alerts = rules.judge(now_snap("2026-12-07T10:00:00", loads=False), [], {})
        self.assertEqual([a for a in alerts if a.key.startswith("BEHIND")], [])

    def test_a_weekend_is_judged_against_weekend_history(self) -> None:
        weekday_history = days(MON, 9, "07:30")
        sat = now_snap("2026-12-12T08:20:00", loads=False)
        alerts = rules.judge(sat, [], {}, weekday_history)
        self.assertEqual([a for a in alerts if a.key.startswith("BEHIND")], [])

    def test_eta_line_has_usual_and_today(self) -> None:
        history = days(MON, 9, "07:30")
        self.assertIn("No table load yet", forecast.eta_line(history, MON, {"load_first": None}))
        self.assertIn("First table load today 07:40", forecast.eta_line(history, MON, {"load_first": "07:40"}))
        self.assertIn("No usual time yet", forecast.eta_line([], MON, {"load_first": None}))


class ForecastRunTest(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_history_records_the_morning_marks(self) -> None:
        from tools import pulse as run_pulse
        from watch import mailer

        s = now_snap("2026-12-07T08:20:00", loads=True)
        run_pulse.run(self.root, s, mailer.MailSettings("file", (), ("PULSE",), ""), lambda *a: None)
        import json

        row = json.loads(
            (self.root / "sandbox" / "pulse" / "history.jsonl").read_text(encoding="utf-8").splitlines()[-1]
        )
        self.assertEqual(row["marks"], {"sftp_first": "06:12", "load_first": "07:31"})

    def test_control_room_shows_the_early_warning_line(self) -> None:
        from tools import pulse as run_pulse
        from watch import mailer

        history = days(MON, 9, "07:30")
        import json

        (self.root / "sandbox" / "pulse").mkdir(parents=True)
        (self.root / "sandbox" / "pulse" / "history.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in history), encoding="utf-8"
        )
        run_pulse.run(
            self.root,
            now_snap("2026-12-07T08:20:00", loads=False),
            mailer.MailSettings("file", (), ("PULSE",), ""),
            lambda *a: None,
        )
        page = (self.root / "sandbox" / "pulse" / "control_room.html").read_text(encoding="utf-8")
        self.assertIn("Morning early warning", page)
        self.assertIn("No table load yet today", page)

    def test_drill_morning_late_warns(self) -> None:
        from tools import drill

        drill.run_drill("morning_late", self.root / "sandbox" / "drill", date(2026, 12, 8))
        import json

        latest = json.loads(
            (self.root / "sandbox" / "drill" / "sandbox" / "pulse" / "latest.json").read_text(encoding="utf-8")
        )
        self.assertIn("BEHIND", [a["key"].split(":")[0] for a in latest["alerts"]])


if __name__ == "__main__":
    unittest.main()
