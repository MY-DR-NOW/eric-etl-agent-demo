"""ETL Pulse: rules, collector and run. The cases replay real ETL incidents from 2026-11-30 to 2026-12-03 (shapes only)."""

import json
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path, PureWindowsPath
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import pulse as run_pulse  # noqa: E402
from tools import pulse_collect  # noqa: E402
from watch import mailer  # noqa: E402
from watch import pulse  # noqa: E402

DAY = "2026-12-03"  # a Thursday


def snap(now: str = DAY + "T13:40:00", **parts: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "now": now,
        "etl": {
            "readable": True,
            "last_line": DAY + " 13:24:01",
            "lines_today": 900,
            "unparsed_today": 0,
            "runs": [],
            "loaded": [],
            "failed": [],
            "schema": [],
        },
        "lock": {"readable": True, "present": False},
        "poller": {
            "readable": True,
            "last_line": DAY + "T13:35:02",
            "last_result": "WAIT",
            "results_today": {"WAIT": 40},
            "failed_loads": [],
            "last_seen_load_id": 103,
        },
        "gate": {"readable": True, "mailed_today": ["MORNING_LOADED"]},
        "audit": {"readable": True, "mtime": DAY + "T13:30:00"},
        "sftp": {
            "readable": True,
            "runs_today": [
                {
                    "name": "daily_sftp_20261203_061503.log",
                    "mtime": DAY + "T06:15:51",
                    "completed": True,
                    "downloaded": 60,
                    "failed": 0,
                    "skipped": 22000,
                }
            ],
        },
    }
    for k, v in parts.items():
        base[k] = dict(base[k], **v) if isinstance(v, dict) else v
    return base


def keys(alerts: List[pulse.Alert]) -> List[str]:
    return [a.key.split(":")[0] for a in alerts]


class RulesTest(unittest.TestCase):
    def test_quiet_day_has_no_alerts(self) -> None:
        self.assertEqual(pulse.judge(snap()), [])

    def test_refresh_running_with_fresh_lock_is_not_an_alert(self) -> None:
        # 12/03 13:34: afternoon refresh held the lock since 11:35, heartbeat fresh, log quiet 10 min: fine.
        s = snap(
            DAY + "T13:34:30",
            lock={
                "present": True,
                "mtime": DAY + "T13:34:03",
                "started": DAY + "T11:35:02",
                "label": "afternoon refresh",
            },
            poller={"last_line": DAY + "T11:30:02"},
        )
        self.assertEqual(pulse.judge(s), [])

    def test_stale_lock_is_critical(self) -> None:
        s = snap(
            DAY + "T14:10:00",
            lock={
                "present": True,
                "mtime": DAY + "T13:34:03",
                "started": DAY + "T11:35:02",
                "label": "afternoon refresh",
            },
        )
        a = pulse.judge(s)
        self.assertEqual(a[0].level, pulse.CRITICAL)
        self.assertIn("LOCK_STALE", keys(a))

    def test_long_quiet_log_under_fresh_lock_warns(self) -> None:
        s = snap(
            DAY + "T14:40:00",
            lock={
                "present": True,
                "mtime": DAY + "T14:39:03",
                "started": DAY + "T11:35:02",
                "label": "afternoon refresh",
            },
        )
        self.assertIn("ETL_QUIET", keys(pulse.judge(s)))

    def test_new_failed_refresh_is_critical_once_known_is_quiet(self) -> None:
        s = snap(poller={"failed_loads": [102, 103]})
        self.assertEqual(keys(pulse.judge(s, known_failed=[102])), ["REFRESH_FAILED"])
        self.assertEqual(pulse.judge(s, known_failed=[102, 103]), [])

    def test_failed_table_not_reloaded_is_critical(self) -> None:
        s = snap(etl={"failed": [{"ts": DAY + " 09:02:00", "table": "MDN__ORDER_PROC_2"}]})
        a = pulse.judge(s)
        self.assertEqual((a[0].level, keys(a)), (pulse.CRITICAL, ["LOAD_FAILED"]))
        s["etl"]["loaded"] = [{"ts": DAY + " 10:00:00", "table": "MDN__ORDER_PROC_2", "src": 5, "bad": 0}]
        self.assertEqual(pulse.judge(s), [])

    def test_bad_equals_source_warns_once_per_count(self) -> None:
        # 12/03 13:24 PRE_AR_CHG_2: src=191,528 bad=191,528.
        s = snap(
            etl={
                "loaded": [
                    {
                        "ts": DAY + " 13:24:01",
                        "table": "MDN__PRE_AR_CHG_2",
                        "src": 191528,
                        "stg": 191528,
                        "final": 47564118,
                        "bad": 191528,
                    }
                ]
            }
        )
        a = pulse.judge(s)
        self.assertEqual(keys(a), ["BAD_ROWS"])
        self.assertIn("MDN__PRE_AR_CHG_2", a[0].detail)

    def test_failed_run_summary_is_critical(self) -> None:
        s = snap(
            etl={
                "runs": [
                    {
                        "ts": DAY + " 09:00:00",
                        "run_id": 770,
                        "status": "SUCCESS",
                        "success": 35,
                        "failed": 6,
                        "skipped": 0,
                    }
                ]
            }
        )
        self.assertEqual(keys(pulse.judge(s)), ["RUN_FAILED"])

    def test_schema_failure_is_critical(self) -> None:
        s = snap(etl={"schema": [{"ts": DAY + " 11:35:47", "target": "PROD", "status": "FAILED"}]})
        self.assertEqual(keys(pulse.judge(s)), ["SCHEMA"])

    def test_downloader_not_run_by_seven(self) -> None:
        s = snap(DAY + "T07:05:00", sftp={"runs_today": []}, gate={"mailed_today": []})
        self.assertIn("SFTP_NOT_RUN", keys(pulse.judge(s)))
        self.assertNotIn("SFTP_NOT_RUN", keys(pulse.judge(snap(DAY + "T06:55:00", sftp={"runs_today": []}))))

    def test_nothing_new_today_warns_after_cutoff(self) -> None:
        # 12/02 09:00 run: 0 downloaded, 22,610 skipped.
        runs = [
            {
                "name": "daily_sftp_20261203_090002.log",
                "mtime": DAY + "T09:00:32",
                "completed": True,
                "downloaded": 0,
                "failed": 0,
                "skipped": 22610,
            }
        ]
        self.assertIn("SFTP_NOTHING_NEW", keys(pulse.judge(snap(sftp={"runs_today": runs}))))

    def test_audit_behind_downloads_warns(self) -> None:
        # 12/02: downloads at 07:37, audit silent since 07:47 while later downloads landed.
        runs = [
            {
                "name": "daily_sftp_20261203.log",
                "mtime": DAY + "T12:00:00",
                "completed": True,
                "downloaded": 5,
                "failed": 0,
                "skipped": 1,
            }
        ]
        s = snap(sftp={"runs_today": runs}, audit={"mtime": DAY + "T07:47:22"})
        self.assertIn("AUDIT_BEHIND", keys(pulse.judge(s)))

    def test_morning_gate_warn_then_critical(self) -> None:
        self.assertIn("MORNING_LATE", keys(pulse.judge(snap(DAY + "T10:00:00", gate={"mailed_today": []}))))
        self.assertIn("MORNING_NOT_LOADED", keys(pulse.judge(snap(DAY + "T12:05:00", gate={"mailed_today": []}))))
        sat = "2026-12-05T10:00:00"
        self.assertNotIn("MORNING_LATE", keys(pulse.judge(snap(sat, gate={"mailed_today": []}))))

    def test_poller_silent_only_when_no_refresh_runs(self) -> None:
        s = snap(DAY + "T13:40:00", poller={"last_line": DAY + "T13:00:02"})
        self.assertIn("POLLER_SILENT", keys(pulse.judge(s)))
        s["lock"] = {
            "present": True,
            "mtime": DAY + "T13:39:00",
            "started": DAY + "T11:35:02",
            "label": "afternoon refresh",
        }
        self.assertNotIn("POLLER_SILENT", keys(pulse.judge(s)))

    def test_cutoff_alert_from_poller(self) -> None:
        s = snap(DAY + "T14:35:00", poller={"results_today": {"WAIT": 50, "ALERT": 1}, "last_line": DAY + "T14:30:02"})
        self.assertIn("REFRESH_CUTOFF", keys(pulse.judge(s)))

    def test_new_log_format_is_critical(self) -> None:
        s = snap(etl={"lines_today": 10, "unparsed_today": 400})
        self.assertIn("FORMAT", keys(pulse.judge(s)))

    def test_unreadable_source_is_reported_not_guessed(self) -> None:
        a = pulse.judge(snap(sftp={"readable": False}))
        self.assertEqual(keys(a), ["SOURCE"])
        self.assertEqual(pulse.process_status(snap(sftp={"readable": False}), a)["SFTP"], pulse.WARN)

    def test_thresholds_can_be_overridden(self) -> None:
        s = snap(DAY + "T10:00:00", gate={"mailed_today": []})
        self.assertEqual(pulse.judge(s, overrides={"gate_warn_weekday": "10:30"}), [])

    def test_warn_mail_hours(self) -> None:
        w = pulse.Alert("K", pulse.WARN, "LOADS", "t", "d", "x")
        c = pulse.Alert("K", pulse.CRITICAL, "LOADS", "t", "d", "x")
        night = datetime(2026, 12, 3, 23, 0)
        self.assertFalse(pulse.mail_now(w, night))
        self.assertTrue(pulse.mail_now(c, night))


ETL_LINES = [
    "2026-12-03 11:35:47, SCHEMA, SUCCESS, STG: 1 batches OK, 0 failed.",
    "2026-12-03 11:35:47, SCHEMA, SUCCESS, PROD: 1 batches OK, 0 failed.",
    "2026-12-03 13:17:46, TRANSFORM, SUCCESS, PRE_AR_CHG_2 MERGE in 902s | merged=191,528 inserted=0 updated=13,328",
    "2026-12-03 13:24:01, PIPELINE, END, Completed MDN__PRE_AR_CHG_2__2026_12_03_06_09_36.txt — src=191,528, "
    "stg=191,528, final=47,564,118, bad=191,528",
    "2026-12-03 13:30:00, LOAD, FAILED, could not load MDN__PATIENT_3__2026_12_03_06_10_00.txt: SELECT * FROM x WHERE n='A'",
    "2026-12-03 13:40:00, PIPELINE_RUN, SUCCESS, run_id=773 | ETL complete: 50 success, 1 failed, 0 skipped",
    "curated targets from ETL_TABLE_MAP.",
    "2026-12-02 23:00:00, PIPELINE, END, Completed MDN__OLD__2026_12_02_06_00_00.txt — src=1, stg=1, final=1, bad=0",
]


class CollectorTest(unittest.TestCase):
    def test_etl_lines_keep_counts_names_and_words_only(self) -> None:
        out = pulse_collect.parse_etl_lines(ETL_LINES, date(2026, 12, 3))
        self.assertEqual(out["lines_today"], 6)
        self.assertEqual(
            out["loaded"],
            [
                {
                    "ts": "2026-12-03 13:24:01",
                    "table": "MDN__PRE_AR_CHG_2",
                    "src": 191528,
                    "stg": 191528,
                    "final": 47564118,
                    "bad": 191528,
                }
            ],
        )
        self.assertEqual(out["failed"], [{"ts": "2026-12-03 13:30:00", "table": "MDN__PATIENT_3", "cause": "OTHER"}])
        self.assertEqual(
            out["runs"][0],
            {"ts": "2026-12-03 13:40:00", "run_id": 773, "status": "SUCCESS", "success": 50, "failed": 1, "skipped": 0},
        )
        self.assertEqual([s["target"] for s in out["schema"]], ["STG", "PROD"])
        text = json.dumps(out)
        for leak in ("SELECT", "WHERE", "could not", "MERGE"):
            self.assertNotIn(leak, text)

    def test_files_on_disk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "etl_log.csv").write_text("\n".join(ETL_LINES) + "\n", encoding="utf-8")
            (t / "etl_pipeline.lock").write_text("2026-12-03T11:35:02.444420 afternoon refresh", encoding="utf-8")
            (t / "afternoon").mkdir()
            (t / "afternoon" / "poller.log").write_text(
                "2026-12-03T11:25:02 tick result: WAIT\n2026-12-03T11:30:02 tick result: WAIT\n", encoding="utf-8"
            )
            (t / "afternoon" / "state.json").write_text(
                json.dumps({"last_seen_load_id": 103, "failed_loads": [102, 103], "done_dates": ["2026-11-29"]}),
                encoding="utf-8",
            )
            (t / "state.json").write_text(
                json.dumps({"2026-12-03": {"mailed": ["MORNING_LOADED", "bad word"]}}), encoding="utf-8"
            )
            (t / "events.jsonl").write_text("{}\n", encoding="utf-8")
            (t / "logs").mkdir()
            (t / "logs" / "daily_sftp_20261203_090002.log").write_text(
                "x [SKIP] MDN__A__2026_08_07_06_56_29.txt (already downloaded)\n"
                "Summary: 0 downloaded, 0 failed, 22,610 skipped\nDaily SFTP Download Completed\n",
                encoding="utf-8",
            )
            (t / "logs" / "daily_sftp_20261202_090002.log").write_text("old\n", encoding="utf-8")
            env = {
                "ERIC_ETL_LOG": str(t / "etl_log.csv"),
                "ERIC_ETL_LOCK": str(t / "etl_pipeline.lock"),
                "ERIC_POLLER_DIR": str(t / "afternoon"),
                "ERIC_GATE_STATE": str(t / "state.json"),
                "ERIC_AUDIT_LOG": str(t / "events.jsonl"),
                "ERIC_SFTP_LOGS": str(t / "logs"),
            }
            s = pulse_collect.collect(datetime(2026, 12, 3, 13, 45), env)
        self.assertEqual(s["lock"]["label"], "afternoon refresh")
        self.assertEqual(s["lock"]["started"], "2026-12-03T11:35:02")
        self.assertEqual(s["poller"]["failed_loads"], [102, 103])
        self.assertEqual(s["poller"]["results_today"], {"WAIT": 2})
        self.assertEqual(s["gate"]["mailed_today"], ["MORNING_LOADED"])
        self.assertEqual(len(s["sftp"]["runs_today"]), 1)
        self.assertEqual(s["sftp"]["runs_today"][0]["downloaded"], 0)
        self.assertEqual(s["sftp"]["runs_today"][0]["skipped"], 22610)
        self.assertTrue(s["sftp"]["runs_today"][0]["completed"])

    def test_downloader_summary_in_the_current_format(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "daily_sftp_20261204_090005.log").write_text(
                "2026-12-04 09:00:35,242 INFO [SKIP] MDN__VisitFact__2026_12_02_06_32_28.txt (already downloaded)\n"
                "2026-12-04 09:00:35,255 INFO Downloaded   : 0\n"
                "2026-12-04 09:00:35,255 INFO Skipped      : 22876\n"
                "2026-12-04 09:00:35,255 INFO Failed       : 0\n"
                "2026-12-04 09:00:35,255 INFO ==== Daily SFTP Download Completed ====\n",
                encoding="utf-8-sig",
            )
            out = pulse_collect.read_sftp(folder, date(2026, 12, 4))
        run = out["runs_today"][0]
        self.assertEqual((run["downloaded"], run["failed"], run["skipped"]), (0, 0, 22876))
        self.assertTrue(run["completed"])

    def test_missing_sources_are_marked_not_readable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {k: str(Path(tmp) / "nope") for k in pulse_collect.DEFAULT_PATHS}
            s = pulse_collect.collect(datetime(2026, 12, 3, 9, 0), env)
        for part in ("etl", "poller", "gate", "audit", "sftp"):
            self.assertFalse(s[part]["readable"], part)
        self.assertFalse(s["lock"]["present"])


class RunTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.sent: List[str] = []
        self.settings = mailer.MailSettings("file", (), ("PULSE",), "")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def go(self, s: Dict[str, Any]) -> int:
        return run_pulse.run(self.root, s, self.settings, lambda smtp, to, text: self.sent.append(text))

    def mails(self) -> List[str]:
        box = self.root / "sandbox" / "mail"
        return sorted(p.name for p in box.glob("*.eml")) if box.exists() else []

    def test_first_run_takes_old_failures_as_history(self) -> None:
        self.assertEqual(self.go(snap(poller={"failed_loads": [102, 103]})), 0)
        self.assertEqual(self.mails(), [])
        self.assertEqual(self.go(snap(DAY + "T13:55:00", poller={"failed_loads": [102, 103, 104]})), 1)
        self.assertEqual(len(self.mails()), 1)

    def test_a_problem_is_mailed_once(self) -> None:
        self.go(snap())  # baseline
        bad = snap(
            DAY + "T14:10:00",
            lock={
                "present": True,
                "mtime": DAY + "T13:34:03",
                "started": DAY + "T11:35:02",
                "label": "afternoon refresh",
            },
        )
        self.assertEqual(self.go(bad), 1)
        bad["now"] = DAY + "T14:25:00"
        self.go(bad)
        self.assertEqual(len(self.mails()), 1)
        body = (self.root / "sandbox" / "mail" / self.mails()[0]).read_text(encoding="utf-8")
        self.assertIn("ETL lock is stale", body)

    def test_board_and_history_are_written(self) -> None:
        self.go(snap(etl={"loaded": [{"ts": DAY + " 13:24:01", "table": "MDN__X", "src": 10, "bad": 10}]}))
        out = self.root / "sandbox" / "pulse"
        page = (out / "board.html").read_text(encoding="utf-8")
        self.assertIn("Eric ETL Pulse", page)
        self.assertIn("Every row flagged bad", page)
        self.assertEqual(len((out / "history.jsonl").read_text(encoding="utf-8").splitlines()), 1)
        latest = json.loads((out / "latest.json").read_text(encoding="utf-8"))
        self.assertEqual(latest["status"]["LOADS"], "WARN")

    def test_no_pulse_in_send_on_means_no_message(self) -> None:
        self.settings = mailer.MailSettings("file", (), ("FAIL",), "")
        self.go(snap())
        self.go(snap(DAY + "T14:00:00", etl={"schema": [{"ts": DAY + " 11:35", "target": "PROD", "status": "FAILED"}]}))
        self.assertEqual(self.mails(), [])

    def test_board_escapes_text(self) -> None:
        s = snap(lock={"present": True, "mtime": DAY + "T10:00:00", "started": None, "label": "<script>"})
        self.go(s)
        page = (self.root / "sandbox" / "pulse" / "board.html").read_text(encoding="utf-8")
        self.assertNotIn("<script>", page)


class SendPathTest(unittest.TestCase):
    """Send mode with a fake SMTP transport: a real problem is sent once; a failed send is tried again."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        cfg = self.root / "config.json"
        cfg.write_text(
            json.dumps(
                {
                    "smtp": {
                        "server": "smtp.example.invalid",
                        "username": "u",
                        "password": "p",
                        "from": "eric@example.invalid",
                    }
                }
            ),
            encoding="utf-8",
        )
        self.settings = mailer.MailSettings("send", ("team@example.invalid",), ("PULSE",), str(cfg))
        self.sent: List[str] = []
        self.fail = False

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def transport(self, smtp: Dict[str, Any], to: List[str], text: str) -> None:
        if self.fail:
            raise OSError("connection refused")
        self.sent.append(text)

    def bad_lock(self) -> Dict[str, Any]:
        return snap(
            DAY + "T14:10:00",
            lock={
                "present": True,
                "mtime": DAY + "T13:34:03",
                "started": DAY + "T11:35:02",
                "label": "afternoon refresh",
            },
        )

    def test_problem_is_sent_once(self) -> None:
        run_pulse.run(self.root, snap(), self.settings, self.transport)
        self.assertEqual(run_pulse.run(self.root, self.bad_lock(), self.settings, self.transport), 1)
        run_pulse.run(self.root, self.bad_lock(), self.settings, self.transport)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("ETL lock is stale", self.sent[0])
        self.assertNotIn("password", self.sent[0].lower())

    def test_failed_send_is_retried_next_run(self) -> None:
        run_pulse.run(self.root, snap(), self.settings, self.transport)
        self.fail = True
        run_pulse.run(self.root, self.bad_lock(), self.settings, self.transport)
        self.assertEqual(self.sent, [])
        self.fail = False
        run_pulse.run(self.root, self.bad_lock(), self.settings, self.transport)
        self.assertEqual(len(self.sent), 1)


class OpenFailureCountTest(unittest.TestCase):
    def test_a_reloaded_failure_is_not_counted_on_the_board(self) -> None:
        etl = {
            "loaded": [{"ts": "2026-12-07 08:21:30", "table": "HNO_INFO"}],
            "failed": [
                {"ts": "2026-12-07 08:05:58", "table": "HNO_INFO"},
                {"ts": "2026-12-07 10:10:00", "table": "ORDER_PROC"},
            ],
            "last_line": "2026-12-07 10:46:00",
        }
        out = run_pulse.facts({"etl": etl})
        self.assertIn("1 failure line(s) not reloaded", out["LOADS"])

    def test_a_failure_after_the_last_reload_still_counts(self) -> None:
        etl = {
            "loaded": [{"ts": "2026-12-07 08:21:30", "table": "HNO_INFO"}],
            "failed": [{"ts": "2026-12-07 09:00:00", "table": "HNO_INFO"}],
            "last_line": "2026-12-07 10:46:00",
        }
        out = run_pulse.facts({"etl": etl})
        self.assertIn("1 failure line(s) not reloaded", out["LOADS"])


class SettingsTest(unittest.TestCase):
    def test_pulse_is_an_allowed_trigger(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "m.json"
            p.write_text(json.dumps({"mode": "file", "send_on": ["PULSE"]}), encoding="utf-8")
            self.assertEqual(mailer.load_settings(p).send_on, ("PULSE",))

    def test_batch_file_runs_the_pulse(self) -> None:
        bat = (Path(__file__).resolve().parent.parent / "tools" / "run_eric_pulse.bat").read_text(encoding="utf-8")
        self.assertIn("tools\\pulse.py", bat)
        self.assertNotIn("ETL_PROJECT", bat.replace("never changes", ""))  # Eric's batch file points at no ETL folder

    def test_env_paths_default(self) -> None:
        # The VM paths are Windows paths, so judge them as Windows paths (a Linux CI runner would call C:\ relative).
        self.assertTrue(all(PureWindowsPath(v).is_absolute() for v in pulse_collect.DEFAULT_PATHS.values()))


class RegressionTest(unittest.TestCase):
    """12/04 first VM run: a 'Created' INFO line was read as a failed run; a BOM in the mail file refused the settings."""

    def test_created_line_is_not_a_finished_run(self) -> None:
        lines = [
            "2026-12-04 08:36:12, PIPELINE_RUN, INFO, Created ETL_PIPELINE_RUN run_id=775",
            "2026-12-04 09:10:30, PIPELINE_RUN, SUCCESS, run_id=775 | ETL complete: 2",
            "success, 0 failed, 10357 skipped.",
        ]
        out = pulse_collect.parse_etl_lines(lines, date(2026, 12, 4))
        self.assertEqual([r["run_id"] for r in out["runs"]], [775])
        self.assertEqual(out["runs"][0]["status"], "SUCCESS")
        self.assertEqual(pulse.judge(snap(etl=out)), [])

    def test_a_run_that_really_failed_still_alerts(self) -> None:
        lines = ["2026-12-04 09:10:30, PIPELINE_RUN, FAILED, run_id=776 | ETL complete: 1 success, 2 failed, 0 skipped"]
        out = pulse_collect.parse_etl_lines(lines, date(2026, 12, 4))
        self.assertEqual(keys(pulse.judge(snap(etl=out))), ["RUN_FAILED"])

    def test_mail_settings_with_a_bom_are_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "eric_mail.json"
            p.write_text(
                json.dumps({"mode": "file", "recipients": [], "send_on": ["PULSE"], "smtp_config": ""}),
                encoding="utf-8-sig",
            )
            self.assertEqual(mailer.load_settings(p).send_on, ("PULSE",))


if __name__ == "__main__":
    unittest.main()
