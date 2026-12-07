"""Mail (off by default, never leaks the password), the send-once rule, --stamp-now and the VM package."""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock
import zipfile
from datetime import date, datetime, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_watch import line  # noqa: E402
from tools import make_vm_package, refresh_audit_copy, send_brief  # noqa: E402
from watch import mailer, shadow  # noqa: E402

CANARY = "ZZCANARY77"
NOW = datetime(2026, 11, 16, 12, 12)
DAY = date(2026, 11, 16)


class SettingsTest(unittest.TestCase):
    def write(self, data: dict) -> Path:
        d = Path(tempfile.mkdtemp())
        p = d / "eric_mail.json"
        p.write_text(json.dumps(data), encoding="utf-8")
        return p

    def test_shipped_settings_are_file_mode(self) -> None:
        # The shipped file, not the live one: on the VM the default path is C:\ERIC_config, which is in send mode.
        shipped = Path(__file__).resolve().parent.parent / "watch" / "eric_mail.json"
        s = mailer.load_settings(shipped)
        self.assertEqual(s.mode, "file")
        self.assertEqual(s.recipients, ())

    def test_bad_settings_are_errors(self) -> None:
        for bad in (
            {"mode": "loud"},
            {"recipients": ["not an address"]},
            {"send_on": ["SOMETIMES"]},
            {"mode": "send", "recipients": [], "smtp_config": "x"},
            {"mode": "send", "recipients": ["a@b.org"], "smtp_config": ""},
        ):
            with self.assertRaises(ValueError, msg=str(bad)):
                mailer.load_settings(self.write(bad))


class DeliverTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cfg = self.dir / "config.json"
        smtp = {
            "server": "smtp.example.org",
            "port": 587,
            "username": "u",
            "password": CANARY,
            "from": "eric@example.org",
        }
        self.cfg.write_text(json.dumps({"smtp": smtp}), encoding="utf-8")
        self.sent: list = []

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def transport(self, smtp: dict, to: list, text: str) -> None:
        self.sent.append((to, text))

    def test_file_mode_writes_and_never_sends(self) -> None:
        s = mailer.MailSettings("file", ("list@example.org",), ("FAIL",), str(self.cfg))
        out = mailer.deliver(s, "subj", "body", self.dir / "out", NOW, self.transport)
        self.assertIn("not sent", out)
        self.assertEqual(self.sent, [])
        self.assertEqual(len(list((self.dir / "out").glob("*.eml"))), 1)

    def test_send_mode_sends_and_no_file_or_status_holds_the_password(self) -> None:
        s = mailer.MailSettings("send", ("list@example.org",), ("FAIL",), str(self.cfg))
        out = mailer.deliver(s, "subj", "body", self.dir / "out", NOW, self.transport)
        self.assertIn("sent to 1", out)
        self.assertEqual(self.sent[0][0], ["list@example.org"])
        self.assertNotIn(CANARY, out)
        for p in (self.dir / "out").glob("*"):
            self.assertNotIn(CANARY, p.read_text(encoding="utf-8"))
        self.assertNotIn(CANARY, self.sent[0][1])

    def test_failure_status_never_holds_the_password(self) -> None:
        def boom(smtp: dict, to: list, text: str) -> None:
            raise RuntimeError("login failed for " + smtp["password"])

        s = mailer.MailSettings("send", ("list@example.org",), ("FAIL",), str(self.cfg))
        out = mailer.deliver(s, "subj", "body", self.dir / "out", NOW, boom)
        self.assertEqual(out, "not sent: RuntimeError")

    def test_incomplete_smtp_block_is_refused_plainly(self) -> None:
        self.cfg.write_text(json.dumps({"smtp": {"server": "x", "password": CANARY}}), encoding="utf-8")
        s = mailer.MailSettings("send", ("list@example.org",), ("FAIL",), str(self.cfg))
        out = mailer.deliver(s, "subj", "body", self.dir / "out", NOW, self.transport)
        self.assertTrue(out.startswith("not sent"))
        self.assertNotIn(CANARY, out)


class SendBriefTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for d in ("brief", "deadman"):
            (self.root / "sandbox" / d).mkdir(parents=True)
        self.settings = mailer.MailSettings("file", (), ("FAIL", "ANOMALY", "DEADMAN"), "")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def brief(self, second_line: str) -> None:
        text = f"Eric morning brief - Mon 16 Nov 2026, 12:00 MST\n{second_line}\n114 of 114 usual files are in.\n"
        (self.root / "sandbox" / "brief" / "brief_2026-11-16_1200.txt").write_text(text, encoding="utf-8")

    def status(self, text: str) -> None:
        (self.root / "sandbox" / "deadman" / "status_2026-11-16.txt").write_text(text, encoding="utf-8")

    def run_once(self) -> str:
        return send_brief.run(self.root, DAY, time(12, 0), NOW, self.settings, lambda *a: None)

    def test_ok_day_sends_nothing(self) -> None:
        self.brief("OK: All usual files are in and nothing looks wrong.")
        self.status("Eric dead-man check: ALL OK\n")
        self.assertIn("nothing to send", self.run_once())

    def test_problem_goes_once_per_time(self) -> None:
        self.brief("Problem: Something is wrong now. A person needs to act.")
        self.status("ALL OK\n")
        self.assertIn("file mode", self.run_once())
        self.assertIn("already handled", self.run_once())
        mail = next((self.root / "sandbox" / "mail").glob("*.eml")).read_text(encoding="utf-8")
        self.assertIn("Subject: Eric: Problem - Mon 16 Nov 12:00", mail)

    def test_missing_brief_counts_as_a_dead_man_problem(self) -> None:
        self.assertIn("file mode", self.run_once())


class ShortAlertTest(unittest.TestCase):
    BRIEF = (
        "Eric morning brief - Mon 30 Nov 2026, 08:00 MST\n"
        "Problem: Something is wrong now. A person needs to act.\n"
        "86 of 114 usual files are in.\n"
        "\n"
        "Problems:\n"
        "- Empty file: 1 file(s) empty: MDN__DepartmentDim\n"
        "    seen before on Sun 29 Nov (no outcome recorded)\n"
        "- Files missing at 08:00: " + ", ".join(f"MDN__TABLE_{i}" for i in range(40)) + "\n"
        "\n"
        "Notes:\n"
        "- Size not checked: 53 file(s) not size-checked\n"
        "\n"
        "Eric would propose (not carried out; a person decides):\n"
        "- QUARANTINE for Empty file (Medium risk)\n"
        "\n"
        "What to do: Act now on the items above.\n"
    )

    def test_keeps_verdict_problems_and_what_to_do(self) -> None:
        out = send_brief.short_body(self.BRIEF, "Eric dead-man check: ALL OK\n  OK      audit copy\n")
        self.assertIn("Problem: Something is wrong now.", out)
        self.assertIn("- Empty file: 1 file(s) empty: MDN__DepartmentDim", out)
        self.assertIn("What to do: Act now on the items above.", out)
        for dropped in ("seen before", "Size not checked", "Eric would propose", "Notes:", "ALL OK", "audit copy"):
            self.assertNotIn(dropped, out)

    def test_long_problem_line_is_cut(self) -> None:
        out = send_brief.short_body(self.BRIEF, "")
        missing = next(ln for ln in out.splitlines() if ln.startswith("- Files missing"))
        self.assertLessEqual(len(missing), 163)
        self.assertTrue(missing.endswith("..."))

    def test_dead_man_problems_are_kept(self) -> None:
        status = "Eric dead-man check: PROBLEM\n  PROBLEM load list: stale\n  OK      vm tasks\n"
        out = send_brief.short_body(self.BRIEF, status)
        self.assertIn("Dead-man: PROBLEM load list: stale", out)
        self.assertNotIn("vm tasks", out)

    def test_no_brief_still_says_so(self) -> None:
        self.assertIn("No brief was written", send_brief.short_body("", ""))


class StampNowAndPackageTest(unittest.TestCase):
    def test_stamp_now_records_the_copy_time(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "events.jsonl"
            src.write_text(json.dumps(line("2026-11-16 14:30:00")) + "\n", encoding="utf-8")
            dest = Path(tmp) / "copies"
            self.assertEqual(refresh_audit_copy.refresh(src, dest, NOW, "events", stamp_now=True), 0)
            copy = shadow.latest_copy(dest)
            assert copy is not None
            self.assertEqual(shadow.observed_until(copy), NOW.replace(microsecond=0))

    def test_vm_script_publishes_the_loads_stamp_with_the_list(self) -> None:
        # Without the stamp on the share, the laptop's dead-man check reads the load list as stale every quiet day.
        script = (Path(__file__).resolve().parent.parent / "tools" / "run_eric_vm.bat").read_text(encoding="utf-8")
        self.assertIn('copy /Y sandbox\\feed\\loads_latest.copied_at.txt "%ERIC_SHARE_FEED%', script)

    def test_package_has_code_and_manifest_but_no_sandbox_or_data(self) -> None:
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as tmp:
            z = make_vm_package.build(root, Path(tmp), "test")
            with zipfile.ZipFile(str(z)) as zf:
                names = zf.namelist()
                manifest = zf.read("MANIFEST.sha256").decode("utf-8")
            self.assertIn("tools/run_eric_vm.bat", names)
            self.assertIn("vm/install_eric_vm.ps1", names)
            self.assertIn("watch/eric_mail.json", names)
            self.assertFalse([n for n in names if n.startswith(("sandbox/", "data/")) or "__pycache__" in n])
            self.assertEqual(len(manifest.splitlines()), len(names) - 1)


class SettingsLocationTest(unittest.TestCase):
    def test_env_var_picks_a_settings_file_outside_the_code_folder(self) -> None:
        d = Path(tempfile.mkdtemp())
        p = d / "eric_mail.json"
        p.write_text(
            json.dumps({"mode": "file", "recipients": [], "send_on": ["FAIL"], "smtp_config": ""}), encoding="utf-8"
        )
        with mock.patch.dict(os.environ, {"ERIC_MAIL_SETTINGS": str(p)}):
            self.assertEqual(mailer.settings_path(), p)
            self.assertEqual(mailer.load_settings().send_on, ("FAIL",))

    def test_no_env_var_uses_the_file_next_to_the_code(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ERIC_MAIL_SETTINGS", None)
            self.assertEqual(mailer.settings_path(), mailer.SETTINGS_FILE)

    def test_missing_file_is_file_mode_and_sends_nothing(self) -> None:
        with mock.patch.dict(os.environ, {"ERIC_MAIL_SETTINGS": str(Path(tempfile.mkdtemp()) / "none.json")}):
            s = mailer.load_settings()
        self.assertEqual((s.mode, s.recipients), ("file", ()))


if __name__ == "__main__":
    unittest.main()
