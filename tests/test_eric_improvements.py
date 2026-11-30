"""Mail proof, task drift, load failure cause, outcome drafts and the dead-man gap on the scorecard."""

import json
import sys
import tempfile
import unittest
from datetime import date, datetime, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import check_vm_tasks, deadman, draft_outcome, extract_load_log, mail_selftest, shadow_scorecard  # noqa: E402
from watch import loads as loadmod  # noqa: E402
from watch import mailer, shadow  # noqa: E402

NOW = datetime(2026, 11, 24, 12, 30)


def send_settings() -> mailer.MailSettings:
    return mailer.MailSettings("send", ("amaan@example.com",), ("FAIL",), "x.json")


class MailProofTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_file_mode_never_counts_as_proof(self) -> None:
        s = mailer.MailSettings("file", (), ("FAIL",), "")
        self.assertFalse(mail_selftest.run(self.root, NOW, s, lambda *a: None))
        self.assertIsNone(mail_selftest.last_success(self.root))

    def test_send_mode_failure_is_recorded_as_not_ok(self) -> None:
        cfg = self.root / "smtp.json"
        cfg.write_text(json.dumps({"smtp": {"server": "s", "username": "u", "password": "SECRET", "from": "a@b.co"}}))
        s = mailer.MailSettings("send", ("amaan@example.com",), ("FAIL",), str(cfg))

        def boom(*a):
            raise OSError("down")

        self.assertFalse(mail_selftest.run(self.root, NOW, s, boom))
        text = (self.root / "sandbox" / "mail" / "selftest.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("SECRET", text)
        self.assertIsNone(mail_selftest.last_success(self.root))

    def test_send_mode_success_is_proof(self) -> None:
        cfg = self.root / "smtp.json"
        cfg.write_text(json.dumps({"smtp": {"server": "s", "username": "u", "password": "p", "from": "a@b.co"}}))
        s = mailer.MailSettings("send", ("amaan@example.com",), ("FAIL",), str(cfg))
        self.assertTrue(mail_selftest.run(self.root, NOW, s, lambda *a: None))
        self.assertEqual(mail_selftest.last_success(self.root), NOW)

    def test_deadman_mail_check_only_in_send_mode(self) -> None:
        self.assertIsNone(deadman.mail_check(self.root, NOW, None))
        self.assertIsNone(deadman.mail_check(self.root, NOW, mailer.MailSettings("file", (), (), "")))
        ok, text = deadman.mail_check(self.root, NOW, send_settings())[1:]
        self.assertFalse(ok)
        self.assertIn("mail_selftest", text)

    def test_deadman_mail_check_goes_stale_after_a_week(self) -> None:
        path = self.root / "sandbox" / "mail" / "selftest.jsonl"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"ts": "2026-11-10 09:00:00", "mode": "send", "ok": True, "result": "sent"}) + "\n")
        self.assertFalse(deadman.mail_check(self.root, NOW, send_settings())[1])
        path.write_text(json.dumps({"ts": "2026-11-22 09:00:00", "mode": "send", "ok": True, "result": "sent"}) + "\n")
        self.assertTrue(deadman.mail_check(self.root, NOW, send_settings())[1])


class RealTaskListTest(unittest.TestCase):
    def test_the_refresh_tasks_are_on_the_list(self) -> None:
        path = Path(__file__).resolve().parent.parent / "vm" / "expected_tasks.json"
        names = {t["name"] for t in json.loads(path.read_text(encoding="utf-8"))["tasks"]}
        for need in (
            "EPIC File Audit",
            "Daily EPIC SFTP_Downloads",
            "EPIC Night ETL",
            "EPIC Morning Gate",
            "EPIC ETL Pipeline",
            "EPIC Afternoon Refresh Poller",
        ):
            self.assertIn(need, names)


class TaskDriftTest(unittest.TestCase):
    EXPECTED = {
        "tasks": [
            {"name": "EPIC File Audit", "forbidden_args": ["--no-watch", "--no-sftp"]},
            {"name": "ERIC VM 0810"},
        ]
    }

    def snap(self, **audit):
        base = {"name": "EPIC File Audit", "state": "Ready", "arguments": "run_audit.py"}
        base.update(audit)
        return [base, {"name": "ERIC VM 0810", "state": "Ready", "arguments": "08:00"}]

    def test_clean_list_has_no_problems(self) -> None:
        self.assertEqual(check_vm_tasks.compare(self.snap(), self.EXPECTED), [])

    def test_the_11_20_flags_are_caught_by_name_without_printing_arguments(self) -> None:
        got = check_vm_tasks.compare(self.snap(arguments="C:\\x\\run_audit.py --no-watch --no-sftp"), self.EXPECTED)
        self.assertEqual(len(got), 2)
        self.assertTrue(all("C:" not in g for g in got))

    def test_missing_and_disabled_tasks_are_problems(self) -> None:
        got = check_vm_tasks.compare([{"name": "EPIC File Audit", "state": "Disabled", "arguments": ""}], self.EXPECTED)
        self.assertIn("EPIC File Audit: task is Disabled", got)
        self.assertIn("ERIC VM 0810: task not found", got)

    def test_unreadable_list_is_a_problem_and_shows_in_deadman(self) -> None:
        real = check_vm_tasks.live_snapshot
        check_vm_tasks.live_snapshot = lambda: None
        try:
            self.assertEqual(check_vm_tasks.task_problems(), ["the scheduled task list could not be read"])
        finally:
            check_vm_tasks.live_snapshot = real
        tmp = tempfile.TemporaryDirectory()
        try:
            root = Path(tmp.name)
            got = {
                n: (ok, t)
                for n, ok, t in deadman.run_checks(
                    root, NOW, time(12, 0), 3, None, ["EPIC File Audit: task is Disabled"]
                )
            }
            self.assertFalse(got["vm tasks"][0])
            ok_got = {n: ok for n, ok, _ in deadman.run_checks(root, NOW, time(12, 0), 3, None, [])}
            self.assertTrue(ok_got["vm tasks"])
            not_asked = {n for n, _, _ in deadman.run_checks(root, NOW, time(12, 0), 3)}
            self.assertNotIn("vm tasks", not_asked)
        finally:
            tmp.cleanup()

    def test_shipped_expected_file_names_the_audit_task(self) -> None:
        data = json.loads(check_vm_tasks.EXPECTED.read_text(encoding="utf-8"))
        audit = [t for t in data["tasks"] if t["name"] == "EPIC File Audit"][0]
        self.assertIn("--no-watch", audit["forbidden_args"])


class LoadReasonTest(unittest.TestCase):
    def test_request_limit_failure_keeps_only_a_fixed_word(self) -> None:
        line = (
            "2026-11-20 16:10:00, ERROR, FAILED, Load of MDN__EncounterFact__2026_11_20_06_00_00.txt failed: "
            "Msg 10928 resource id 1 The request limit for the database is 30 and has been reached. SELECT secret"
        )
        out = extract_load_log.extract([line], "2026-11-01")
        self.assertEqual(out[0]["reason"], "REQUEST_LIMIT")
        self.assertNotIn("secret", json.dumps(out).lower())

    def test_other_failures_and_loaded_lines_have_no_reason(self) -> None:
        fail = "2026-11-20 16:10:00, ERROR, FAILED, MDN__ProviderDim__2026_11_20_06_00_00.txt timeout"
        done = "2026-11-20 16:20:00, INFO, END, Completed MDN__ProviderDim__2026_11_20_06_00_00.txt"
        for r in extract_load_log.extract([fail, done], "2026-11-01"):
            self.assertNotIn("reason", r)

    def test_reader_accepts_reason_and_refuses_free_text(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        try:
            p = Path(tmp.name) / "l.jsonl"
            base = {"ts": "2026-11-20 16:10:00", "table": "MDN__A", "file_day": "2026-11-20", "status": "FAILED"}
            p.write_text(
                "\n".join(
                    json.dumps(x)
                    for x in (
                        base,
                        {**base, "reason": "REQUEST_LIMIT"},
                        {**base, "reason": "Msg 10928 SELECT x"},
                        {**base, "extra": 1},
                    )
                )
                + "\n",
                encoding="utf-8",
            )
            got, lines, refused = loadmod.read_loads(p)
            self.assertEqual((len(got), lines), (2, 4))
            self.assertEqual(refused, {"bad_reason": 1, "bad_fields": 1})
            self.assertEqual(got[1].reason, "REQUEST_LIMIT")
        finally:
            tmp.cleanup()

    def test_finding_names_the_request_limit_for_still_failed_tables(self) -> None:
        day = date(2026, 11, 20)
        ls = [
            loadmod.Load(datetime(2026, 11, 20, 9, 10), "MDN__A", day, "FAILED", "REQUEST_LIMIT"),
            loadmod.Load(datetime(2026, 11, 20, 9, 11), "MDN__B", day, "FAILED"),
        ]
        out = loadmod.load_findings(ls, day, time(12, 0), {"MDN__A", "MDN__B"}, datetime(2026, 11, 20, 12, 30))
        codes = {f.code: f for f in out}
        self.assertIn("LOAD_FAILED", codes)
        self.assertEqual(codes["LOAD_REQUEST_LIMIT"].level, "INFO")
        self.assertEqual(tuple(codes["LOAD_REQUEST_LIMIT"].tables), ("MDN__A",))

    def test_a_reloaded_table_is_not_reported(self) -> None:
        day = date(2026, 11, 20)
        ls = [
            loadmod.Load(datetime(2026, 11, 20, 9, 10), "MDN__A", day, "FAILED", "REQUEST_LIMIT"),
            loadmod.Load(datetime(2026, 11, 20, 10, 0), "MDN__A", day, "LOADED"),
        ]
        out = loadmod.load_findings(ls, day, time(12, 0), {"MDN__A"}, datetime(2026, 11, 20, 12, 30))
        self.assertEqual({f.code for f in out}, {"LOADED_SO_FAR"})


class DraftOutcomeTest(unittest.TestCase):
    REC = {"day": "2026-11-24", "worst": "FAIL", "first_flag": "07:20", "complete": True}

    def test_flagged_day_drafts_problem_yes(self) -> None:
        text = draft_outcome.draft(self.REC, None, "2026-11-24")
        self.assertIn("--problem yes", text)
        self.assertIn("07:20", text)

    def test_quiet_day_drafts_no_with_a_reminder_to_check(self) -> None:
        text = draft_outcome.draft({**self.REC, "worst": "PASS", "first_flag": None}, None, "2026-11-24")
        self.assertIn("--problem no", text)
        self.assertIn("Check that nothing was wrong", text)

    def test_recorded_day_is_not_redrafted(self) -> None:
        existing = {"real_problem": True, "touches": 2}
        self.assertIn("already recorded", draft_outcome.draft(self.REC, existing, "2026-11-24"))

    def test_missing_record_says_so(self) -> None:
        self.assertIn("No shadow record", draft_outcome.draft(None, None, "2026-11-24"))

    def test_the_drafted_note_passes_the_outcome_note_rules(self) -> None:
        from watch import outcomes

        for rec in (self.REC, {**self.REC, "worst": "PASS", "first_flag": None}):
            cmd = draft_outcome.draft(rec, None, "2026-11-24").splitlines()[-1]
            note = cmd.split('--note "')[1].rstrip('"')
            outcomes.make_entry("2026-11-24", True, None, None, 0, note, datetime(2026, 11, 24))


class DeadmanGapOnScorecardTest(unittest.TestCase):
    def test_history_collects_problem_names_per_day(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        try:
            p = Path(tmp.name) / "history.jsonl"
            rows = [
                {
                    "ts": "2026-11-23 08:30",
                    "day": "2026-11-23",
                    "ok": False,
                    "problems": ["audit copy", "arrivals today"],
                },
                {"ts": "2026-11-23 12:30", "day": "2026-11-23", "ok": True, "problems": []},
                {"ts": "2026-11-24 08:30", "day": "2026-11-24", "ok": False, "problems": ["audit copy"]},
            ]
            p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            got = shadow_scorecard.load_deadman(p)
            self.assertEqual(got["2026-11-23"], ["audit copy", "arrivals today"])
            self.assertNotIn("2026-11-25", got)
        finally:
            tmp.cleanup()

    def test_scorecard_counts_gap_days_without_changing_the_class(self) -> None:
        rec = {
            "day": "2026-11-23",
            "worst": "PASS",
            "first_flag": None,
            "complete": True,
            "proposals": 0,
            "reports": {},
            "results": [],
        }
        out = {
            "2026-11-23": {
                "real_problem": False,
                "touches": 0,
                "note": "",
                "first_notice": None,
                "real_first_load": None,
            }
        }
        card = shadow.scorecard({"2026-11-23": rec}, out, deadman={"2026-11-23": ["audit copy"]})
        self.assertEqual(card["deadman_gap_days"], 1)
        self.assertEqual(card["rows"][0]["class"], "quiet day")
        html = shadow_scorecard.render_html(card)
        self.assertIn("Dead-man", html)
        self.assertIn("audit copy", html)


if __name__ == "__main__":
    unittest.main()
