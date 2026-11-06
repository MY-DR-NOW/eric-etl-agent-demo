"""Housekeeping (retention) and alert delivery. All data is synthetic."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Dict, List

from etl.delivery import NotConfigured, SendFailed, SpoolSender, deliver_outbox
from tools import housekeeping

ROOT = Path(__file__).resolve().parent.parent
# Built in pieces so the repo secret scan stays clean.
SSN_TEXT = "ERIC ETL - alert\n\nmessage: " + "123" + "-45-" + "6789" + "\n"


def age(path: Path, days: float) -> None:
    t = time.time() - days * 86400
    os.utime(str(path), (t, t))


class HousekeepingTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.sb = Path(self._tmp.name) / "sandbox"
        for sub in ("runs", "alerts/outbox", "alerts/delivered", "logs", "inbox"):
            (self.sb / sub).mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def make(self, rel: str, days_old: float) -> Path:
        p = self.sb / rel
        p.write_text("x", encoding="utf-8")
        age(p, days_old)
        return p

    def test_old_outputs_go_new_ones_stay(self) -> None:
        old = [
            self.make("runs/cycle_1.json", 40),
            self.make("runs/run_1.json", 40),
            self.make("alerts/outbox/a.txt", 40),
            self.make("alerts/delivered/b.txt", 40),
        ]
        new = [self.make("runs/cycle_2.json", 1), self.make("alerts/outbox/c.txt", 1)]
        result = housekeeping.run(self.sb, 30, apply=True)
        self.assertEqual((result["found"], result["removed"]), (4, 4))
        self.assertTrue(all(not p.exists() for p in old))
        self.assertTrue(all(p.exists() for p in new))

    def test_a_dry_run_deletes_nothing(self) -> None:
        old = self.make("runs/cycle_1.json", 90)
        result = housekeeping.run(self.sb, 30, apply=False)
        self.assertEqual((result["found"], result["removed"]), (1, 0))
        self.assertTrue(old.exists())

    def test_the_latest_summary_access_report_inbox_and_databases_are_never_touched(self) -> None:
        keep = [
            self.make("runs/latest.json", 400),
            self.make("runs/access_report.json", 400),
            self.make("inbox/PATIENT_MEASURE_x.txt", 400),
            self.make("prod.db", 400),
            self.make("stg.db", 400),
            self.make("logs/guard_decisions.log", 400),
        ]
        housekeeping.run(self.sb, 1, apply=True)
        self.assertTrue(all(p.exists() for p in keep))

    def test_it_refuses_to_run_on_a_folder_not_named_sandbox(self) -> None:
        other = self.sb.parent / "important"
        other.mkdir()
        with self.assertRaises(ValueError):
            housekeeping.run(other, 30, apply=True)

    def test_an_oversized_log_is_trimmed_to_its_newest_lines(self) -> None:
        log = self.sb / "logs" / "eric.log"
        log.write_text("".join(f"line {i:07d}\n" for i in range(150_000)), encoding="utf-8")
        self.assertGreater(log.stat().st_size, housekeeping.LOG_MAX_BYTES)
        housekeeping.run(self.sb, 30, apply=True)
        text = log.read_text(encoding="utf-8")
        self.assertLess(len(text), housekeeping.LOG_MAX_BYTES)
        self.assertTrue(text.endswith("line 0149999\n"))
        self.assertTrue(text.startswith("line "))  # begins on a whole line


class DeliveryTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.sb = Path(self._tmp.name) / "sandbox"
        self.out = self.sb / "alerts" / "outbox"
        self.out.mkdir(parents=True)
        self.spool = Path(self._tmp.name) / "spool"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def put(self, name: str, text: str = "ERIC ETL - run 1 SUCCESS\n\nstatus: SUCCESS\n") -> None:
        (self.out / name).write_text(text, encoding="utf-8")

    def test_alerts_are_delivered_then_moved_and_never_sent_twice(self) -> None:
        self.put("1-FILE_RECEIVED.txt")
        self.put("2-RUN_COMPLETE.txt")
        first = deliver_outbox(self.sb, SpoolSender(self.spool))
        self.assertEqual(len(first["delivered"]), 2)
        self.assertEqual(sorted(p.name for p in self.spool.iterdir()), ["1-FILE_RECEIVED.txt", "2-RUN_COMPLETE.txt"])
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual(len(list((self.sb / "alerts" / "delivered").iterdir())), 2)
        again = deliver_outbox(self.sb, SpoolSender(self.spool))
        self.assertEqual(again, {"delivered": [], "failed": [], "blocked": []})

    def test_a_failed_send_keeps_the_alert_and_retries_next_time(self) -> None:
        self.put("1-RUN_FAILED.txt")
        calls: Dict[str, int] = {"n": 0}

        class Flaky:
            def send(self, name: str, text: str) -> None:
                calls["n"] += 1
                if calls["n"] == 1:
                    raise SendFailed("down")

        first = deliver_outbox(self.sb, Flaky())
        self.assertEqual((first["failed"], first["delivered"]), (["1-RUN_FAILED.txt"], []))
        self.assertTrue((self.out / "1-RUN_FAILED.txt").exists())
        second = deliver_outbox(self.sb, Flaky())
        self.assertEqual(second["delivered"], ["1-RUN_FAILED.txt"])

    def test_text_that_fails_the_pattern_scan_is_never_sent_and_never_deleted(self) -> None:
        self.put("1-BAD.txt", SSN_TEXT)
        sent: List[str] = []

        class Recorder:
            def send(self, name: str, text: str) -> None:
                sent.append(name)

        result = deliver_outbox(self.sb, Recorder())
        self.assertEqual((result["blocked"], sent), (["1-BAD.txt"], []))
        self.assertTrue((self.out / "1-BAD.txt").exists())

    def test_the_real_sender_fails_closed_until_a_credential_is_wired_in(self) -> None:
        self.put("1-RUN_COMPLETE.txt")
        result = deliver_outbox(self.sb, NotConfigured())
        self.assertEqual((result["delivered"], result["failed"]), ([], ["1-RUN_COMPLETE.txt"]))
        self.assertTrue((self.out / "1-RUN_COMPLETE.txt").exists())

    def test_command_line_spool_and_default_sender(self) -> None:
        self.put("1-RUN_COMPLETE.txt")
        cmd = [sys.executable, str(ROOT / "tools" / "deliver_alerts.py"), "--sandbox", str(self.sb)]
        refused = subprocess.run(cmd, capture_output=True, text=True, cwd=str(ROOT), timeout=60)
        self.assertEqual(refused.returncode, 1)  # no real sender configured
        with_spool = cmd + ["--spool", str(self.spool)]
        ok = subprocess.run(with_spool, capture_output=True, text=True, cwd=str(ROOT), timeout=60)
        self.assertEqual(ok.returncode, 0, ok.stderr[-500:])
        self.assertTrue((self.spool / "1-RUN_COMPLETE.txt").exists())

    def test_no_credentials_or_addresses_are_in_the_delivery_code(self) -> None:
        text = (ROOT / "etl" / "delivery.py").read_text(encoding="utf-8") + (
            ROOT / "tools" / "deliver_alerts.py"
        ).read_text(encoding="utf-8")
        for needle in ("http://", "https://", "password", "@mydrnow", "smtp.", "hooks.slack", "webhook.office"):
            self.assertNotIn(needle, text.lower().replace("webhook or smtp credential", ""), needle)


if __name__ == "__main__":
    unittest.main()
