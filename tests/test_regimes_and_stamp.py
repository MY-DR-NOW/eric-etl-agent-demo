"""Regimes (recorded schedules over a date range) and the copy stamp (when the audit log was last seen)."""

import json
import sys
import tempfile
import unittest
from datetime import date, datetime, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_watch import TABLES, event, line, make_history  # noqa: E402
from tools import refresh_audit_copy  # noqa: E402
from watch import checker, shadow  # noqa: E402
from watch.events import read_events  # noqa: E402

MON = date(2026, 11, 9)
SAT = date(2026, 11, 14)


def write(path: Path, data: object) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


class RegimeFileTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def load(self, entries: object) -> list:
        return checker.load_regimes(write(self.dir / "r.json", {"regimes": entries}))

    def test_missing_file_means_no_regimes(self) -> None:
        self.assertEqual(checker.load_regimes(self.dir / "none.json"), [])

    def test_weekend_cutoff_applies_only_on_weekends_from_its_start(self) -> None:
        regs = self.load([{"name": "w", "from": "2026-11-07", "days": ["sat", "sun"], "cutoff": "09:30", "note": "n"}])
        self.assertEqual(checker.rules_for(SAT, {}, regs), ([], time(9, 30)))
        self.assertEqual(checker.rules_for(MON, {}, regs), ([], checker.CUTOFF))
        self.assertEqual(checker.rules_for(date(2026, 10, 31), {}, regs), ([], checker.CUTOFF))

    def test_not_due_joins_one_day_waivers_and_ends_on_its_to_date(self) -> None:
        regs = self.load([{"name": "n", "from": "2026-11-09", "to": "2026-11-10", "not_due": ["T001"], "note": "n"}])
        waived, _ = checker.rules_for(MON, {MON: ["T002"]}, regs)
        self.assertEqual(waived, ["T001", "T002"])
        self.assertEqual(checker.rules_for(date(2026, 11, 11), {}, regs)[0], [])

    def test_bad_entries_are_errors(self) -> None:
        bad = [
            [{"from": "2026-11-07", "cutoff": "09:30", "note": "n"}],  # no name
            [{"name": "x", "from": "2026-11-07", "cutoff": "09:30"}],  # no note
            [{"name": "x", "from": "2026-11-07", "note": "n"}],  # does nothing
            [{"name": "x", "from": "2026-11-07", "to": "2026-11-01", "cutoff": "09:30", "note": "n"}],
            [{"name": "x", "from": "2026-11-07", "days": ["saturday"], "cutoff": "09:30", "note": "n"}],
            [{"name": "x", "from": "2026-11-07", "not_due": "T001", "note": "n"}],
            [{"name": "x", "from": "not a date", "cutoff": "09:30", "note": "n"}],
        ]
        for entries in bad:
            with self.assertRaises((ValueError, KeyError), msg=str(entries)):
                self.load(entries)

    def test_two_cutoffs_on_one_day_are_an_error(self) -> None:
        regs = self.load(
            [
                {"name": "a", "from": "2026-11-01", "cutoff": "09:00", "note": "n"},
                {"name": "b", "from": "2026-11-01", "days": ["sat"], "cutoff": "09:30", "note": "n"},
            ]
        )
        self.assertEqual(checker.rules_for(MON, {}, regs)[1], time(9, 0))
        with self.assertRaises(ValueError):
            checker.rules_for(SAT, {}, regs)

    def test_shipped_file_loads(self) -> None:
        checker.load_regimes()  # raises if the shipped file is malformed


class LaterCutoffTest(unittest.TestCase):
    def test_weekend_files_at_0905_are_not_missing_at_0800_with_a_0930_cutoff(self) -> None:
        hist = make_history(date(2026, 11, 9), 5)
        today = [event(SAT, "09:05", t) for t in TABLES]
        days = checker.group_by_day(hist + today)
        usual = checker.evaluate(days, SAT, time(8, 0))
        self.assertEqual(usual.verdict, checker.FAIL)
        moved = checker.evaluate(days, SAT, time(8, 0), cutoff=time(9, 30))
        self.assertEqual(moved.verdict, checker.WAIT)  # weekday pace is not used to judge a weekend clock
        self.assertIn("CUTOFF_MOVED", [f.code for f in moved.findings])
        self.assertNotIn("CUTOFF_MOVED", moved.codes())  # INFO only, never an alarm by itself
        self.assertNotEqual(checker.evaluate(days, SAT, time(12, 0), cutoff=time(9, 30)).verdict, checker.FAIL)

    def test_files_still_missing_after_a_later_cutoff_still_fail(self) -> None:
        hist = make_history(date(2026, 11, 9), 5)
        days = checker.group_by_day(hist + [event(SAT, "09:05", t) for t in TABLES[1:]])
        v = checker.evaluate(days, SAT, time(12, 0), cutoff=time(9, 30))
        self.assertEqual(v.verdict, checker.FAIL)
        self.assertIn("MISSING_AT_CUTOFF", v.codes())


class CopyStampTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.src = self.dir / "feed" / "events_latest.jsonl"
        self.src.parent.mkdir()
        self.dest = self.dir / "copies"
        # one morning: everything in by 07:30 MST (14:30 UTC)
        lines = [line("2026-11-12 14:30:00", t) for t in TABLES]
        self.src.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
        self.now = datetime(2026, 11, 12, 10, 11)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def stamp(self, text: str) -> None:
        refresh_audit_copy.stamp_path(self.src).write_text(text, encoding="utf-8")

    def only_copy(self) -> Path:
        copies = sorted(self.dest.glob("events_*.jsonl"))
        self.assertEqual(len(copies), 1)
        return copies[0]

    def test_no_stamp_keeps_the_old_rule(self) -> None:
        self.assertEqual(refresh_audit_copy.refresh(self.src, self.dest, self.now), 0)
        self.assertIsNone(shadow.observed_until(self.only_copy()))

    def test_stamp_is_recorded_and_lets_later_times_be_judged(self) -> None:
        self.stamp("2026-11-12T10:05:03\r\n")
        refresh_audit_copy.refresh(self.src, self.dest, self.now)
        copy = self.only_copy()
        seen = shadow.observed_until(copy)
        self.assertEqual(seen, datetime(2026, 11, 12, 10, 5, 3))
        events = read_events(copy).events
        day = date(2026, 11, 12)
        times = [time(7, 0), time(8, 0), time(12, 0)]
        without = shadow.judge_day(events, day, times)
        self.assertEqual(without["unjudged"], ["08:00", "12:00"])
        with_stamp = shadow.judge_day(events, day, times, seen=seen)
        self.assertEqual(with_stamp["unjudged"], ["12:00"])  # 12:00 is after the stamp: still not judged

    def test_stamp_in_the_future_or_before_the_last_event_is_ignored(self) -> None:
        for bad in ("2026-11-12T11:00:00", "2026-11-12T07:00:00", "yesterday"):
            for p in self.dest.glob("*"):
                p.unlink()
            self.stamp(bad)
            refresh_audit_copy.refresh(self.src, self.dest, self.now)
            self.assertIsNone(shadow.observed_until(self.only_copy()), bad)

    def test_unchanged_log_with_a_later_stamp_moves_the_seen_time_forward_only(self) -> None:
        self.stamp("2026-11-12T08:30:00")
        refresh_audit_copy.refresh(self.src, self.dest, self.now)
        self.stamp("2026-11-12T10:05:00")
        refresh_audit_copy.refresh(self.src, self.dest, self.now)
        copy = self.only_copy()  # no second copy for the same content
        self.assertEqual(shadow.observed_until(copy), datetime(2026, 11, 12, 10, 5))
        self.stamp("2026-11-12T09:00:00")
        refresh_audit_copy.refresh(self.src, self.dest, self.now)
        self.assertEqual(shadow.observed_until(copy), datetime(2026, 11, 12, 10, 5))

    def test_meta_file_is_not_mistaken_for_a_copy(self) -> None:
        self.stamp("2026-11-12T10:05:00")
        refresh_audit_copy.refresh(self.src, self.dest, self.now)
        newest = shadow.latest_copy(self.dest)
        assert newest is not None
        self.assertTrue(newest.name.endswith(".jsonl"))


class SmallByDesignTest(unittest.TestCase):
    def test_small_ok_is_read_and_only_on_its_days(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            path = write(
                Path(d) / "r.json",
                {"regimes": [{"name": "n", "from": "2026-11-02", "days": ["mon"], "small_ok": ["T000"], "note": "x"}]},
            )
            regs = checker.load_regimes(path)
        self.assertEqual(checker.small_ok_for(MON, regs), {"T000"})
        self.assertEqual(checker.small_ok_for(date(2026, 11, 10), regs), set())
        self.assertEqual(checker.small_ok_for(date(2026, 10, 26), regs), set())

    def test_small_ok_alone_is_a_valid_entry(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            path = write(
                Path(d) / "r.json",
                {"regimes": [{"name": "n", "from": "2026-11-02", "small_ok": ["T000"], "note": "x"}]},
            )
            self.assertEqual(len(checker.load_regimes(path)), 1)

    def test_small_file_on_its_day_is_info_and_elsewhere_still_warns(self) -> None:
        hist = make_history(date(2026, 11, 1), 8)
        today = [event(MON, "07:30", t) for t in TABLES[1:]] + [event(MON, "07:30", "T000", size=100)]
        days = checker.group_by_day(hist + today)
        plain = checker.evaluate(days, MON, time(8, 0), small_ok=[])
        self.assertIn("SIZE_SHORT", plain.codes())
        allowed = checker.evaluate(days, MON, time(8, 0), small_ok=["T000"])
        self.assertNotIn("SIZE_SHORT", allowed.codes())
        self.assertIn("SIZE_SMALL_EXPECTED", [f.code for f in allowed.findings])
        self.assertNotIn(allowed.verdict, (checker.ANOMALY, checker.FAIL))


if __name__ == "__main__":
    unittest.main()
