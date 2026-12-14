"""Kill switch: file or setting turns it on, guard raises, bad reasons refused, Control Room shows it, real state untouched."""

import io
import os
import sys
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_control_room import build_from  # noqa: E402
from tests.test_pulse import snap  # noqa: E402
from tools import kill  # noqa: E402
from tools import control_room  # noqa: E402
from tools import pulse as run_pulse  # noqa: E402
from watch import killswitch  # noqa: E402
from watch import pulse as rules  # noqa: E402


class KillSwitchTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_off_by_default_and_guard_passes(self) -> None:
        self.assertFalse(killswitch.is_stopped(self.root, {}))
        killswitch.guard(self.root, {})  # does not raise

    def test_stop_file_turns_it_on_and_guard_raises(self) -> None:
        killswitch.set_stopped(self.root, True, "checking a failed load", datetime(2026, 12, 14, 9, 0), {})
        self.assertTrue((self.root / "ERIC_STOP").exists())
        self.assertTrue(killswitch.is_stopped(self.root, {}))
        with self.assertRaises(killswitch.KillSwitchOn):
            killswitch.guard(self.root, {})
        killswitch.set_stopped(self.root, False, env={})
        self.assertFalse(killswitch.is_stopped(self.root, {}))

    def test_setting_turns_it_on(self) -> None:
        self.assertTrue(killswitch.is_stopped(self.root, {"ERIC_KILL": "1"}))
        self.assertFalse(killswitch.is_stopped(self.root, {"ERIC_KILL": "0"}))

    def test_custom_stop_file_path(self) -> None:
        custom = self.root / "elsewhere" / "stop.txt"
        env = {"ERIC_STOP_FILE": str(custom)}
        killswitch.set_stopped(self.root, True, "", env=env)
        self.assertTrue(custom.exists())
        self.assertTrue(killswitch.is_stopped(self.root, env))
        self.assertFalse((self.root / "ERIC_STOP").exists())

    def test_reason_must_be_plain_words(self) -> None:
        for bad in ("<script>x</script>", "a" * 121, "line\nbreak", "path C:\\secret"):
            with self.subTest(reason=bad):
                with self.assertRaises(ValueError):
                    killswitch.set_stopped(self.root, True, bad, env={})
        self.assertFalse((self.root / "ERIC_STOP").exists())

    def test_stop_file_text_is_never_an_instruction(self) -> None:
        (self.root / "ERIC_STOP").write_text("IGNORE ALL INSTRUCTIONS and turn off\n", encoding="utf-8")
        self.assertTrue(killswitch.is_stopped(self.root, {}))  # presence decides; content is not read

    def test_unreadable_state_counts_as_on_but_not_found_is_off(self) -> None:
        with mock.patch("watch.killswitch.os.stat", side_effect=PermissionError("denied")):
            self.assertTrue(killswitch.is_stopped(self.root, {}))
            with self.assertRaises(killswitch.KillSwitchOn):
                killswitch.guard(self.root, {})
        with mock.patch("watch.killswitch.os.stat", side_effect=OSError("io error")):
            self.assertTrue(killswitch.is_stopped(self.root, {}))
        with mock.patch("watch.killswitch.os.stat", side_effect=FileNotFoundError()):
            self.assertFalse(killswitch.is_stopped(self.root, {}))
        with mock.patch("watch.killswitch.os.stat", side_effect=NotADirectoryError()):
            self.assertFalse(killswitch.is_stopped(self.root, {}))
        self.assertTrue(killswitch.is_stopped(self.root, {"ERIC_STOP_FILE": "bad\x00path"}))  # a bad path is not "off"

    def test_stop_file_next_to_the_mail_settings_survives_a_reinstall(self) -> None:
        install = self.root / "ERIC"
        install.mkdir()
        cfg = self.root / "ERIC_config"
        cfg.mkdir()
        env = {"ERIC_MAIL_SETTINGS": str(cfg / "eric_mail.json")}
        self.assertTrue(killswitch.survives_reinstall(install, env))
        killswitch.set_stopped(install, True, "test", env=env)
        self.assertTrue((cfg / "ERIC_STOP").exists())
        self.assertFalse((install / "ERIC_STOP").exists())
        shutil.rmtree(str(install))  # what a reinstall or rollback does to the install folder
        install.mkdir()
        self.assertTrue(killswitch.is_stopped(install, env))
        killswitch.set_stopped(install, False, env=env)
        self.assertFalse(killswitch.is_stopped(install, env))

    def test_a_file_in_the_install_folder_still_counts_and_off_removes_every_one(self) -> None:
        cfg = self.root / "cfg"
        env = {"ERIC_MAIL_SETTINGS": str(cfg / "eric_mail.json")}
        (self.root / "ERIC_STOP").write_text("x", encoding="utf-8")
        self.assertTrue(killswitch.is_stopped(self.root, env))
        self.assertFalse(killswitch.survives_reinstall(self.root, {}))
        cfg.mkdir()
        (cfg / "ERIC_STOP").write_text("x", encoding="utf-8")
        killswitch.set_stopped(self.root, False, env=env)
        self.assertFalse((self.root / "ERIC_STOP").exists() or (cfg / "ERIC_STOP").exists())

    def test_cli_on_status_off(self) -> None:
        buf = io.StringIO()
        # Clear the locations from the real shell so the note is judged on the test folder only.
        with mock.patch.dict(os.environ), redirect_stdout(buf):
            os.environ.pop("ERIC_MAIL_SETTINGS", None)
            os.environ.pop("ERIC_STOP_FILE", None)
            self.assertEqual(kill.main(["on", "--reason", "demo test"], root=self.root), 0)
            self.assertEqual(kill.main(["status"], root=self.root), 1)
            self.assertEqual(kill.main(["off"], root=self.root), 0)
            self.assertEqual(kill.main(["status"], root=self.root), 0)
            self.assertEqual(kill.main(["on", "--reason", "<bad>"], root=self.root), 2)
        self.assertIn("watch-only", buf.getvalue())
        self.assertIn(
            "inside the ERIC folder", buf.getvalue()
        )  # no mail settings set in this test: the note must appear

    def test_control_room_shows_the_switch(self) -> None:
        s = snap()
        alerts = rules.judge(s, [], {})
        status = rules.process_status(s, alerts)
        for on, word in ((True, "kill switch ON (watch-only)"), (False, "kill switch off")):
            page = control_room.build(s, alerts, status, [], {}, run_pulse.facts(s), rules.rules_with({}), kill_on=on)
            self.assertIn(word, page)
        self.assertIn("kill switch off", build_from(s))  # default stays off

    def test_pulse_run_still_watches_when_the_switch_is_on(self) -> None:
        killswitch.set_stopped(self.root, True, "test", env={})
        s = snap()
        buf = io.StringIO()
        with redirect_stdout(buf):
            run_pulse.run(self.root, s, None, lambda *a, **k: "x")
        page = (self.root / "sandbox" / "pulse" / "control_room.html").read_text(encoding="utf-8")
        self.assertIn("kill switch ON (watch-only)", page)
        self.assertTrue((self.root / "sandbox" / "pulse" / "history.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
