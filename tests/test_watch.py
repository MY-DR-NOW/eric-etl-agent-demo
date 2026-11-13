"""Tests for the watch layer: event reader, Checker, decision log, replay tool. All data here is made up."""

import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import replay_mornings  # noqa: E402
from watch import checker, decisions  # noqa: E402
from watch.events import Event, _Refuse, parse_event, read_events  # noqa: E402

KEY = "a" * 64
TABLES = ["T%03d" % i for i in range(60)]


def line(utc: str, table: str = "T001", status: str = "DONE", size: Any = 1000) -> Dict[str, Any]:
    return {
        "event_utc": utc,
        "table_name": table,
        "file_name": table + "__2026_01_01_00_00_00.txt",
        "stage": "SFTP",
        "status": status,
        "size_bytes": size,
        "row_count": None,
        "col_count": None,
        "duration_sec": 1,
        "event_key": KEY,
        "detail": "free text",
        "source_ref": "20260101_000000",
    }


def event(day: date, hhmm: str, table: str, status: str = "DONE", size: int = 1000) -> Event:
    h, m = hhmm.split(":")
    ts = datetime.combine(day, time(int(h), int(m)))
    return Event(ts + timedelta(hours=7), ts, table, table + ".txt", "SFTP", status, size, None, None, 1, KEY)


def make_history(first: date, n: int, hhmm: str = "07:30") -> List[Event]:
    return [event(first + timedelta(days=i), hhmm, t) for i in range(n) for t in TABLES]


class ReaderTest(unittest.TestCase):
    def test_good_line_keeps_named_fields_only(self) -> None:
        e = parse_event(line("2026-11-05 14:30:00"))
        self.assertEqual(e.table, "T001")
        self.assertEqual(e.ts.hour, 7)  # UTC 14:30 is MST 07:30
        self.assertFalse(hasattr(e, "detail"))
        self.assertFalse(hasattr(e, "source_ref"))

    def test_text_that_could_hide_a_sign_in_or_server_is_refused(self) -> None:
        for bad in ("user@example.com", "tcp:server,1433", "a\\b", "x y", ""):
            with self.assertRaises(_Refuse):
                parse_event(line("2026-11-05 14:30:00", table=bad))
        with self.assertRaises(_Refuse):
            parse_event(line("2026-11-05 14:30:00", status="done now"))

    def test_bad_numbers_and_times_are_refused(self) -> None:
        for bad in (-1, "12", True, 1.5):
            with self.assertRaises(_Refuse):
                parse_event(line("2026-11-05 14:30:00", size=bad))
        with self.assertRaises(_Refuse):
            parse_event(line("not a time"))

    def test_read_counts_refusals_and_names_dropped_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "e.jsonl"
            p.write_text(
                json.dumps(line("2026-11-05 14:30:00"))
                + "\n{broken\n"
                + json.dumps(line("2026-11-05 14:31:00", table="bad name"))
                + "\n\n",
                encoding="utf-8",
            )
            r = read_events(p)
        self.assertEqual(r.lines, 3)
        self.assertEqual(len(r.events), 1)
        self.assertEqual(r.refused, {"not_json": 1, "bad_table_name": 1})
        self.assertEqual(r.dropped_fields, ["detail", "source_ref"])


class CheckerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.hist = make_history(date(2026, 11, 2), 5)  # Mon to Fri, all in at 07:30
        self.day = date(2026, 11, 9)  # the next Monday

    def run_day(self, extra: List[Event], as_of: str) -> checker.Verdict:
        days = checker.group_by_day(self.hist + extra)
        h, m = as_of.split(":")
        return checker.evaluate(days, self.day, time(int(h), int(m)))

    def full_day(self, hhmm: str = "07:30") -> List[Event]:
        return [event(self.day, hhmm, t) for t in TABLES]

    def test_normal_morning_passes(self) -> None:
        v = self.run_day(self.full_day(), "08:00")
        self.assertEqual(v.verdict, checker.PASS)
        self.assertEqual((v.arrived, v.expected), (60, 60))
        self.assertEqual(v.ready_at, time(7, 30))

    def test_files_still_due_before_cutoff_is_wait(self) -> None:
        v = self.run_day([event(self.day, "06:00", t) for t in TABLES[:50]], "06:30")
        self.assertEqual(v.verdict, checker.WAIT)

    def test_missing_at_cutoff_is_fail(self) -> None:
        v = self.run_day([event(self.day, "07:30", t) for t in TABLES[:55]], "08:00")
        self.assertEqual(v.verdict, checker.FAIL)
        self.assertIn("MISSING_AT_CUTOFF", v.codes())

    def test_empty_file_is_fail_even_with_no_history(self) -> None:
        days = checker.group_by_day([event(self.day, "07:00", "T001", status="EMPTY", size=0)])
        v = checker.evaluate(days, self.day, time(8, 0))
        self.assertEqual(v.verdict, checker.FAIL)
        self.assertIn("EMPTY_FILE", v.codes())
        self.assertIn("HISTORY_SHORT", v.codes())

    def test_interrupted_then_redone_is_not_a_fail(self) -> None:
        evs = self.full_day()
        evs.append(event(self.day, "07:10", "T001", status="INTERRUPTED"))
        self.assertEqual(self.run_day(evs, "08:00").verdict, checker.PASS)

    def test_interrupted_and_never_redone_is_fail(self) -> None:
        evs = [event(self.day, "07:30", t) for t in TABLES[1:]]
        evs.append(event(self.day, "07:10", "T000", status="INTERRUPTED"))
        v = self.run_day(evs, "07:40")
        self.assertEqual(v.verdict, checker.FAIL)
        self.assertIn("UNFINISHED_DOWNLOAD", v.codes())

    def test_behind_the_usual_pace_is_anomaly(self) -> None:
        v = self.run_day([event(self.day, "06:00", t) for t in TABLES[:6]], "07:40")
        self.assertEqual(v.verdict, checker.ANOMALY)
        self.assertIn("PACE_BEHIND", v.codes())

    def test_everything_in_but_much_later_than_usual_is_anomaly(self) -> None:
        v = self.run_day(self.full_day("09:30"), "12:00")
        self.assertEqual(v.verdict, checker.ANOMALY)
        self.assertIn("LATE_COMPLETE", v.codes())

    def test_much_smaller_and_much_larger_files_are_flagged(self) -> None:
        evs = [event(self.day, "07:30", t) for t in TABLES[2:]]
        evs.append(event(self.day, "07:30", "T000", size=100))
        evs.append(event(self.day, "07:30", "T001", size=5000))
        v = self.run_day(evs, "08:00")
        self.assertEqual(v.verdict, checker.ANOMALY)
        self.assertEqual(v.codes(), ["SIZE_SHORT"])  # larger is a note (GROWTH_LEVEL), smaller is a warning
        self.assertIn("SIZE_GROWTH", [f.code for f in v.findings])

    def test_table_whose_size_swings_a_lot_is_not_size_checked(self) -> None:
        sizes = [100, 800, 300, 1000, 150]  # T000 differs more than 4 times between recent days
        hist = [e for e in self.hist if e.table != "T000"]
        hist += [event(date(2026, 11, 2) + timedelta(days=i), "07:30", "T000", size=n) for i, n in enumerate(sizes)]
        self.hist = hist
        evs = [event(self.day, "07:30", t) for t in TABLES[1:]]
        evs.append(event(self.day, "07:30", "T000", size=90000))
        v = self.run_day(evs, "08:00")
        self.assertEqual(v.verdict, checker.PASS)
        self.assertIn("SIZE_UNSTABLE", [f.code for f in v.findings])
        self.assertEqual(v.codes(), [])

    def test_waived_table_is_not_waited_for_but_others_still_are(self) -> None:
        evs = [event(self.day, "07:30", t) for t in TABLES[3:]]
        days = checker.group_by_day(self.hist + evs)
        plain = checker.evaluate(days, self.day, time(8, 0))
        self.assertEqual(plain.verdict, checker.FAIL)
        waived = checker.evaluate(days, self.day, time(8, 0), waived=TABLES[:2])
        self.assertEqual(waived.verdict, checker.FAIL)  # T002 is still missing
        self.assertEqual(waived.expected, plain.expected - 2)
        self.assertIn("WAIVED", [f.code for f in waived.findings])
        missing = [f for f in waived.findings if f.code == "MISSING_AT_CUTOFF"][0].tables
        self.assertEqual(missing, ("T002",))
        both = checker.evaluate(days, self.day, time(8, 0), waived=TABLES[:3])
        self.assertEqual(both.verdict, checker.PASS)

    def test_waiver_does_not_hide_an_empty_file(self) -> None:
        evs = [event(self.day, "07:30", t) for t in TABLES[1:]] + [
            event(self.day, "07:15", "T000", status="EMPTY", size=0)
        ]
        v = checker.evaluate(checker.group_by_day(self.hist + evs), self.day, time(8, 0), waived=["T000"])
        self.assertEqual(v.verdict, checker.FAIL)
        self.assertIn("EMPTY_FILE", v.codes())

    def test_empty_file_just_seen_is_still_due_not_an_alarm(self) -> None:
        evs = [event(self.day, "07:30", t) for t in TABLES[1:]] + [
            event(self.day, "07:50", "T000", status="EMPTY", size=0)
        ]
        v = self.run_day(evs, "08:00")
        self.assertEqual(v.verdict, checker.FAIL)  # T000 also still missing at the cutoff
        v = self.run_day(evs, "07:55")
        self.assertIn("EMPTY_RECENT", [f.code for f in v.findings])
        self.assertEqual(v.verdict, checker.WAIT)
        self.assertEqual(v.arrived, len(TABLES) - 1)

    def test_empty_file_older_than_the_grace_and_not_redone_is_fail(self) -> None:
        evs = [event(self.day, "07:00", t) for t in TABLES[1:]] + [
            event(self.day, "07:10", "T000", status="EMPTY", size=0)
        ]
        v = self.run_day(evs, "07:50")
        self.assertIn("EMPTY_FILE", v.codes())
        self.assertEqual(v.verdict, checker.FAIL)

    def test_empty_file_later_redone_is_not_an_alarm(self) -> None:
        evs = self.full_day("07:30")[1:] + [
            event(self.day, "07:05", "T000", status="EMPTY", size=0),
            event(self.day, "07:25", "T000"),
        ]
        v = self.run_day(evs, "08:00")
        self.assertEqual(v.verdict, checker.PASS)
        self.assertIn("EMPTY_THEN_DONE", [f.code for f in v.findings])

    def test_a_good_copy_followed_by_an_empty_one_still_counts_as_empty(self) -> None:
        evs = self.full_day("07:00") + [event(self.day, "07:10", "T000", status="EMPTY", size=0)]
        v = self.run_day(evs, "07:20")
        self.assertIn("EMPTY_RECENT", [f.code for f in v.findings])
        self.assertEqual(v.verdict, checker.WAIT)  # not PASS: the newest copy is empty
        self.assertEqual(v.arrived, len(TABLES) - 1)

    def test_checker_does_not_use_events_after_as_of(self) -> None:
        self.assertEqual(self.run_day(self.full_day(), "07:00").arrived, 0)


class WaiversFileTest(unittest.TestCase):
    def write(self, text: str) -> Path:
        d = Path(tempfile.mkdtemp())
        p = d / "waivers.json"
        p.write_text(text, encoding="utf-8")
        return p

    def test_reads_dates_and_tables_and_ignores_comment_keys(self) -> None:
        p = self.write('{"_readme": "x", "2026-11-09": {"tables": ["T1", "T2"], "note": "moved"}}')
        self.assertEqual(checker.load_waivers(p), {date(2026, 11, 9): ["T1", "T2"]})

    def test_missing_file_means_none(self) -> None:
        self.assertEqual(checker.load_waivers(Path(tempfile.mkdtemp()) / "nope.json"), {})

    def test_bad_entries_are_errors_not_ignored(self) -> None:
        for bad in (
            '{"2026-11-09": {"tables": "T1"}}',
            '{"2026-11-09": {"tables": [""]}}',
            '{"not a date": {"tables": []}}',
        ):
            with self.assertRaises(ValueError):
                checker.load_waivers(self.write(bad))

    def test_shipped_file_is_valid_and_empty(self) -> None:
        self.assertEqual(checker.load_waivers(), {})


class DecisionLogTest(unittest.TestCase):
    def test_record_and_read_back(self) -> None:
        conn = sqlite3.connect(":memory:")
        conn.execute(decisions.DDL)
        found = [checker.Finding("MISSING_AT_CUTOFF", "FAIL", "5 missing", ("T001",))]
        v = checker.Verdict(date(2026, 11, 9), time(8, 0), checker.FAIL, 60, 55, None, 5, found)
        decisions.record(conn, v, datetime(2026, 11, 9, 15, 0))
        rows = decisions.read_all(conn)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["verdict"], "FAIL")
        self.assertEqual(rows[0]["action"], "none")
        self.assertEqual(rows[0]["finding_codes"], "MISSING_AT_CUTOFF")
        conn.close()

    def test_module_has_no_update_or_delete(self) -> None:
        names = [n for n in dir(decisions) if not n.startswith("_")]
        self.assertEqual([n for n in names if "update" in n.lower() or "delete" in n.lower()], [])


class ReplayTest(unittest.TestCase):
    def test_replay_writes_log_and_page_and_skips_times_after_the_copy_ends(self) -> None:
        evs = make_history(date(2026, 11, 2), 6)  # Nov 2 to 7
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "e.jsonl"
            rows = [json.dumps(line(e.ts_utc.strftime("%Y-%m-%d %H:%M:%S"), e.table)) for e in evs]
            p.write_text("\n".join(rows), encoding="utf-8")
            db = Path(tmp) / "d.db"
            res = replay_mornings.replay(p, date(2026, 11, 6), date(2026, 11, 8), [time(8, 0)], db)
            self.assertEqual(len(res["verdicts"]), 1)  # the copy ends Nov 7 07:30, so later times are not judged
            self.assertEqual(res["skipped"], ["2026-11-07 08:00", "2026-11-08 08:00"])
            conn = sqlite3.connect(str(db))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM agent_decisions").fetchone()[0], 1)
            conn.close()
            notes: Optional[Dict[str, Any]] = {"days": {"2026-11-06": {"note": "<b>x</b>"}}, "source": "s"}
            page = replay_mornings.render_html(res, notes or {})
            self.assertIn("&lt;b&gt;x&lt;/b&gt;", page)


if __name__ == "__main__":
    unittest.main()
