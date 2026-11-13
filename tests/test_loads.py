"""The VM-side load-log extractor, the strict load reader, and load findings."""

import json
import sys
import tempfile
import unittest
from datetime import date, datetime, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_watch import TABLES, event, make_history  # noqa: E402
from tools import extract_load_log, morning_brief, refresh_audit_copy  # noqa: E402
from watch import checker, loads, shadow  # noqa: E402

DAY = date(2026, 11, 13)
LOG = [
    "2026-11-13 07:40:01, INFO, START, Run 700 started",
    "2026-11-13 07:41:10, INFO, END, Completed MDN__T000__2026_11_13_06_00_00.txt - src=10, stg=10, final=10, bad=0",
    "2026-11-13 07:42:00, ERROR, FAILED, INSERT INTO x VALUES ('Jane Doe', '1970-01-01') MDN__T001__2026_11_13_06_00_00.txt",
    "2026-11-13 07:43:00, INFO, END, Completed MDN_FULL__T002__2026_11_12_06_00_00_part2.txt - src=1",
    "2026-11-13 07:44:00, ERROR, FAILED, something with no file name and a canary value ZZCANARY42",
    "2026-10-01 07:00:00, INFO, END, Completed MDN__OLD__2026_10_01_06_00_00.txt - src=1",
    "not a log line at all",
]


class ExtractTest(unittest.TestCase):
    def test_only_time_table_day_and_status_are_kept(self) -> None:
        got = extract_load_log.extract(LOG, "2026-11-01")
        self.assertEqual(
            got,
            [
                {"ts": "2026-11-13 07:41:10", "table": "MDN__T000", "file_day": "2026-11-13", "status": "LOADED"},
                {"ts": "2026-11-13 07:42:00", "table": "MDN__T001", "file_day": "2026-11-13", "status": "FAILED"},
                {"ts": "2026-11-13 07:43:00", "table": "MDN_FULL__T002", "file_day": "2026-11-12", "status": "LOADED"},
            ],
        )
        text = json.dumps(got)
        for secret in ("Jane", "1970", "ZZCANARY42", "INSERT", "src="):
            self.assertNotIn(secret, text)

    def test_main_writes_list_and_stamp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp) / "etl_log.csv", Path(tmp) / "loads_latest.jsonl"
            src.write_text("\n".join(LOG) + "\n", encoding="utf-8")
            self.assertEqual(extract_load_log.main(["--source", str(src), "--out", str(out), "--days", "100000"]), 0)
            self.assertEqual(len(out.read_text(encoding="utf-8").splitlines()), 4)
            self.assertTrue((Path(tmp) / "loads_latest.copied_at.txt").exists())
            self.assertFalse((Path(tmp) / "loads_latest.jsonl.tmp").exists())


class ReaderTest(unittest.TestCase):
    def read(self, rows: list) -> tuple:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "l.jsonl"
            p.write_text("\n".join(r if isinstance(r, str) else json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            return loads.read_loads(p)

    def test_good_line_is_kept(self) -> None:
        got, n, refused = self.read(
            [{"ts": "2026-11-13 07:41:10", "table": "MDN__T000", "file_day": "2026-11-13", "status": "LOADED"}]
        )
        self.assertEqual((len(got), n, refused), (1, 1, {}))

    def test_anything_odd_is_refused(self) -> None:
        good = {"ts": "2026-11-13 07:41:10", "table": "MDN__T000", "file_day": "2026-11-13", "status": "LOADED"}
        bad = [
            dict(good, note="free text"),
            {k: v for k, v in good.items() if k != "status"},
            dict(good, table="MDN T000; DROP"),
            dict(good, status="DONE"),
            dict(good, ts="yesterday"),
            "not json",
        ]
        got, n, refused = self.read(bad)
        self.assertEqual((len(got), n), (0, 6))
        self.assertEqual(sum(refused.values()), 6)


def L(hhmm: str, table: str, status: str = "LOADED", fday: date = DAY) -> loads.Load:
    h, m = hhmm.split(":")
    return loads.Load(datetime.combine(DAY, time(int(h), int(m))), table, fday, status)


class FindingsTest(unittest.TestCase):
    def test_failed_and_not_reloaded_is_fail(self) -> None:
        f = loads.load_findings([L("07:42", "T001", "FAILED")], DAY, time(8, 0), {"T001"}, datetime(2026, 11, 13, 9, 0))
        self.assertEqual([x.code for x in f], ["LOAD_FAILED", "LOADED_SO_FAR"])
        self.assertEqual(f[0].tables, ("T001",))

    def test_failed_then_loaded_is_not_a_failure(self) -> None:
        ls = [L("07:42", "T001", "FAILED"), L("07:50", "T001")]
        f = loads.load_findings(ls, DAY, time(8, 0), {"T001"}, datetime(2026, 11, 13, 9, 0))
        self.assertEqual([x.code for x in f], ["LOADED_SO_FAR"])
        self.assertIn("1 of 1", f[0].text)

    def test_other_days_and_later_times_do_not_count(self) -> None:
        ls = [L("07:42", "T001", "FAILED", date(2026, 11, 12)), L("08:30", "T002", "FAILED")]
        f = loads.load_findings(ls, DAY, time(8, 0), {"T001", "T002"}, datetime(2026, 11, 13, 9, 0))
        self.assertEqual([x.code for x in f], ["LOADED_SO_FAR"])

    def test_list_that_does_not_reach_the_time_judges_nothing(self) -> None:
        f = loads.load_findings(
            [L("07:42", "T001", "FAILED")], DAY, time(12, 0), {"T001"}, datetime(2026, 11, 13, 9, 0)
        )
        self.assertEqual([x.code for x in f], ["LOAD_LOG_BEHIND"])
        self.assertEqual(f[0].level, "INFO")

    def test_a_fail_makes_the_verdict_fail_and_nothing_softens_it(self) -> None:
        days = checker.group_by_day(make_history(date(2026, 11, 6), 5) + [event(DAY, "07:30", t) for t in TABLES])
        v = checker.evaluate(days, DAY, time(8, 0))
        self.assertEqual(v.verdict, checker.PASS)
        failed = loads.add_to(v, days[DAY], [L("07:42", "T001", "FAILED")], datetime(2026, 11, 13, 9, 0))
        self.assertEqual(failed.verdict, checker.FAIL)
        self.assertIn("LOAD_FAILED", failed.codes())
        fine = loads.add_to(v, days[DAY], [L("07:42", "T001")], datetime(2026, 11, 13, 9, 0))
        self.assertEqual(fine.verdict, checker.PASS)


class WiringTest(unittest.TestCase):
    def test_load_list_copies_and_judges_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            feed = Path(tmp) / "loads_latest.jsonl"
            rows = [{"ts": "2026-11-13 07:42:00", "table": "T001", "file_day": "2026-11-13", "status": "FAILED"}]
            feed.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            (Path(tmp) / "loads_latest.copied_at.txt").write_text("2026-11-13T12:05:00", encoding="utf-8")
            dest = Path(tmp) / "load_copy"
            now = datetime(2026, 11, 13, 12, 10)
            self.assertEqual(refresh_audit_copy.refresh(feed, dest, now, "loads"), 0)
            copy = shadow.latest_copy(dest, "loads")
            assert copy is not None
            self.assertTrue(copy.name.startswith("loads_"))
            got, _, _ = loads.read_loads(copy)
            reach = loads.load_covered(got, shadow.observed_until(copy))
            evs = make_history(date(2026, 11, 6), 5) + [event(DAY, "07:30", t) for t in TABLES]
            text = morning_brief.build_brief(evs, DAY, time(12, 0), datetime(2026, 11, 13, 12, 5), {}, got, reach)
            self.assertIn("Load failed", text)
            self.assertIn("T001", text)
            self.assertIn("What to do: Act now", text)


class BatchFileTest(unittest.TestCase):
    def test_batch_files_have_no_stray_control_characters_and_call_real_scripts(self) -> None:
        root = Path(__file__).resolve().parent.parent
        for bat in (root / "tools").glob("*.bat"):
            text = bat.read_text(encoding="utf-8", errors="replace")
            odd = [c for c in text if ord(c) < 32 and c not in (chr(13), chr(10))]
            self.assertEqual(odd, [], bat.name)
            for line in text.splitlines():
                for word in line.split():
                    if word.startswith("tools") and word.endswith(".py"):
                        self.assertTrue((root / word.replace(chr(92), "/")).exists(), f"{bat.name}: {word}")


if __name__ == "__main__":
    unittest.main()
