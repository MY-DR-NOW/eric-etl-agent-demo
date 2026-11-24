"""Dead-man check: stale or missing pieces of the daily chain, and load failures never loaded after."""

import json
import sys
import tempfile
import unittest
from datetime import date, datetime, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_watch import line  # noqa: E402
from tools import deadman  # noqa: E402
from watch import shadow  # noqa: E402
from watch.loads import Load  # noqa: E402

NOW = datetime(2026, 11, 13, 12, 30)


class DeadmanTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for d in ("audit_copy", "load_copy", "shadow", "brief"):
            (self.root / "sandbox" / d).mkdir(parents=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def audit(self, utc: str, stamp: str = "") -> None:
        p = self.root / "sandbox" / "audit_copy" / "events_20261113_121000.jsonl"
        p.write_text(json.dumps(line(utc)) + "\n", encoding="utf-8")
        if stamp:
            shadow.write_observed(p, datetime.fromisoformat(stamp))

    def loads(self, rows: list, stamp: str = "") -> None:
        p = self.root / "sandbox" / "load_copy" / "loads_20261113_121000.jsonl"
        p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        if stamp:
            shadow.write_observed(p, datetime.fromisoformat(stamp))

    def chain_ran(self) -> None:
        (self.root / "sandbox" / "shadow" / "days.jsonl").write_text(
            json.dumps({"day": "2026-11-13"}) + "\n", encoding="utf-8"
        )
        (self.root / "sandbox" / "brief" / "brief_2026-11-13_1200.txt").write_text("x", encoding="utf-8")

    def result(self, now: datetime = NOW) -> dict:
        return {name: (ok, text) for name, ok, text in deadman.run_checks(self.root, now, time(12, 0), 3)}

    def test_everything_fresh_is_all_ok(self) -> None:
        self.audit("2026-11-13 14:30:00", "2026-11-13T12:05:00")
        self.loads(
            [{"ts": "2026-11-13 08:00:00", "table": "T1", "file_day": "2026-11-13", "status": "LOADED"}],
            "2026-11-13T12:05:00",
        )
        self.chain_ran()
        got = self.result()
        self.assertTrue(all(ok for ok, _ in got.values()), got)
        self.assertEqual(
            set(got), {"audit copy", "arrivals today", "load list", "shadow run", "brief", "open failures"}
        )

    def test_copy_without_stamp_from_the_morning_is_stale_at_1230(self) -> None:
        self.audit("2026-11-13 14:30:00")  # last event 07:30 MST, no stamp
        self.chain_ran()
        ok, text = self.result()["audit copy"]
        self.assertFalse(ok)
        self.assertIn("stale", text)

    def test_missing_copy_shadow_and_brief_are_problems(self) -> None:
        got = self.result()
        self.assertEqual(got["audit copy"], (False, "no copy found"))
        self.assertFalse(got["shadow run"][0])
        self.assertFalse(got["brief"][0])
        self.assertNotIn("load list", got)  # never set up: not judged

    def test_before_the_shadow_task_only_copies_are_judged(self) -> None:
        self.audit("2026-11-13 14:30:00", "2026-11-13T09:00:00")
        got = self.result(datetime(2026, 11, 13, 9, 0))
        self.assertEqual(set(got), {"audit copy", "arrivals today"})
        self.assertTrue(got["audit copy"][0])

    def test_failure_never_reloaded_is_open_and_reloaded_is_not(self) -> None:
        ls = [
            Load(datetime(2026, 11, 11, 16, 6), "DEP_2", date(2026, 11, 11), "FAILED"),
            Load(datetime(2026, 11, 13, 8, 30), "ED", date(2026, 11, 13), "FAILED"),
            Load(datetime(2026, 11, 13, 9, 30), "ED", date(2026, 11, 13), "LOADED"),
            Load(datetime(2026, 11, 1, 8, 0), "OLD", date(2026, 11, 1), "FAILED"),
        ]
        self.assertEqual(deadman.open_failures(ls, date(2026, 11, 13), 3), [(date(2026, 11, 11), "DEP_2")])

    def test_main_writes_status_and_exit_code(self) -> None:
        code = deadman.main(["--now", "2026-11-13 12:30", "--root", str(self.root)])
        self.assertEqual(code, 1)
        text = (self.root / "sandbox" / "deadman" / "status_2026-11-13.txt").read_text(encoding="utf-8")
        self.assertIn("PROBLEM", text)


if __name__ == "__main__":
    unittest.main()
