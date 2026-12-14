"""Weekly scorecard: counts and words only, one recipient chosen by hand, nothing mailed by default."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import weekly_scorecard  # noqa: E402
from watch import mailer, weekly  # noqa: E402

TODAY = date(2026, 12, 18)


def row(day: str, worst: str = "OK", new=(), alerts=(), mail: str = "nothing new to send") -> dict:  # type: ignore[type-arg]
    return {"now": day + "T09:00:00", "worst": worst, "new": list(new), "alerts": list(alerts), "mail": mail}


class BuildTest(unittest.TestCase):
    def test_a_quiet_week(self) -> None:
        hist = [row(f"2026-12-{d}") for d in range(12, 19)]
        subject, body = weekly.build(hist, TODAY, {}, [], [])
        self.assertEqual(subject, "ERIC weekly scorecard 12-12 to 12-18")
        self.assertIn("Checks run: 7. Days with checks: 7 of 7.", body)
        self.assertIn("No problem was raised this week.", body)
        self.assertNotIn("Still open", body)

    def test_problems_age_and_outcomes(self) -> None:
        key = "BAD_ROWS:2026-12-18:3"
        hist = [row("2026-12-16", "WARN", [key.replace("12-18", "12-16")], [key.replace("12-18", "12-16")])]
        hist.append(row("2026-12-17", "WARN", [], [key.replace("12-18", "12-17")]))
        hist.append(row("2026-12-18", "WARN", [], [key], "sent to 2 recipient(s); copy in x.eml"))
        outs = {"2026-12-16": {"real_problem": True}, "2026-12-17": {"real_problem": False}}
        wdd = [{"date": "2026-12-18", "action": "RELOAD_TABLE", "certain": True}, {"date": "2026-11-01", "action": "x"}]
        _, body = weekly.build(hist, TODAY, outs, ["2026-12-14", "2026-12-15"], wdd)
        self.assertIn("BAD_ROWS:", body)
        self.assertIn("Mails sent: 1.", body)
        self.assertIn("open 3 day(s) in a row (since 12-16)", body)
        self.assertIn("Outcomes recorded this week: 2 of 7 (1 problem day(s)).", body)
        self.assertIn("Days still without an outcome: 12-14, 12-15.", body)
        self.assertIn("Demo-mode proposals this week: 1 (1 reload(s)", body)
        self.assertIn("changes nothing in the ETL", body)

    def test_old_rows_are_left_out(self) -> None:
        hist = [row("2026-11-01", "CRITICAL", ["LOCK_STALE:x"], ["LOCK_STALE:x"]), row("2026-12-18")]
        _, body = weekly.build(hist, TODAY, {}, [], [])
        self.assertNotIn("LOCK_STALE", body)

    def test_empty_history_still_builds(self) -> None:
        _, body = weekly.build([], TODAY, {}, [], [])
        self.assertIn("Checks run: 0. Days with checks: 0 of 7.", body)


class ToolTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        out = self.root / "sandbox" / "pulse"
        out.mkdir(parents=True)
        (out / "history.jsonl").write_text(json.dumps(row("2026-12-18")) + "\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_tool(self, args: list) -> "tuple[int, str]":  # type: ignore[type-arg]
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = weekly_scorecard.main(args + ["--day", "2026-12-18"], root=self.root)
        return code, buf.getvalue()

    def test_prints_and_mails_nothing_by_default(self) -> None:
        code, out = self.run_tool([])
        self.assertEqual(code, 0)
        self.assertIn("ERIC weekly scorecard", out)
        self.assertFalse((self.root / "sandbox" / "mail").exists())

    def test_one_recipient_in_file_mode(self) -> None:
        settings = mailer.MailSettings("file", ("a@example.com", "b@example.com"), ("PULSE",), "")
        with mock.patch.object(mailer, "load_settings", return_value=settings):
            code, out = self.run_tool(["--to", "me@example.com"])
        self.assertEqual(code, 0)
        self.assertIn("not sent", out)
        eml = next((self.root / "sandbox" / "mail").glob("*.eml")).read_text(encoding="utf-8")
        self.assertIn("me@example.com", eml)
        self.assertNotIn("a@example.com", eml)

    def test_bad_address_and_bad_day_are_refused(self) -> None:
        code, out = self.run_tool(["--to", "not-an-address"])
        self.assertEqual(code, 2)
        self.assertIn("not an e-mail address", out)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(weekly_scorecard.main(["--day", "soon"], root=self.root), 2)


if __name__ == "__main__":
    unittest.main()
