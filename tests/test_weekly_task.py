"""The Pulse launcher publishes the team feed; the weekly scorecard task installs for one address only and writes no path or address."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import pulse as run_pulse  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class LauncherAndInstallerTest(unittest.TestCase):
    def test_pulse_launcher_publishes_the_feed(self) -> None:
        bat = (ROOT / "tools" / "run_eric_pulse.bat").read_text(encoding="utf-8")
        self.assertIn("--publish-feed", bat)
        self.assertIn("ERIC_STORAGE_DIR", bat)

    def test_weekly_launcher_reads_settings_not_literals(self) -> None:
        bat = (ROOT / "tools" / "run_weekly_scorecard.bat").read_text(encoding="utf-8")
        self.assertIn("weekly_scorecard.py", bat)
        self.assertIn("%ERIC_FEED_DIR%", bat)
        self.assertIn("%ERIC_WEEKLY_TO%", bat)
        self.assertNotIn("@", bat.replace("@echo off", ""))  # no address is written into the file

    def test_weekly_installer_takes_one_address_and_registers_a_weekly_task(self) -> None:
        ps1 = (ROOT / "tools" / "install_weekly_task.ps1").read_text(encoding="utf-8")
        self.assertIn("Register-ScheduledTask", ps1)
        self.assertIn("-Weekly", ps1)
        self.assertIn("exactly one e-mail address", ps1)
        self.assertNotIn("audit_feed", ps1)  # no share path is written into the installer

    def test_a_failing_feed_never_stops_the_pulse(self) -> None:
        snap = json.loads((ROOT / "tests" / "fixtures" / "pulse" / "ok_weekday.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            share = Path(tmp) / "share"
            share.mkdir()
            out = io.StringIO()
            with mock.patch.object(run_pulse, "publish_feed", side_effect=ValueError("boom")), redirect_stdout(out):
                code = run_pulse.run(
                    Path(tmp) / "eric", snap, None, lambda *a, **k: "x", publish=share, publish_feed_on=True
                )
            self.assertEqual(code, 0)
            self.assertIn("feed not published: ValueError", out.getvalue())
            self.assertTrue((share / "eric_board.html").exists())  # the board still went out

    def test_dev_rehearsal_is_dev_only_and_names_the_etl_reset(self) -> None:
        doc = (ROOT / "docs" / "dev-rehearsal.md").read_text(encoding="utf-8")
        self.assertIn("DEV only", doc)
        self.assertIn("status='PENDING', attempt_count=0", doc)
        self.assertIn("never a second load", doc)


if __name__ == "__main__":
    unittest.main()
