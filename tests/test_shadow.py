"""Tests for shadow mode: audit copy refresh, outcome recorder, day runner, scorecard. All data is made up."""

import json
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.test_watch import line, make_history  # noqa: E402
from tools import record_outcome, refresh_audit_copy, shadow_day, shadow_scorecard  # noqa: E402
from watch import outcomes, shadow  # noqa: E402
from watch.events import Event  # noqa: E402
from watch.providers import TemplateWriter  # noqa: E402

NOW = datetime(2026, 11, 12, 18, 0)


def write_events(path: Path, events: List[Event], extra: Optional[List[Dict[str, Any]]] = None) -> None:
    rows = [line(e.ts_utc.strftime("%Y-%m-%d %H:%M:%S"), e.table) for e in events] + (extra or [])
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def rec(
    day: str, worst: str, first_flag: Optional[str], complete: bool = True, ready: Optional[str] = None
) -> Dict[str, Any]:
    return {
        "day": day,
        "complete": complete,
        "worst": worst,
        "first_flag": first_flag,
        "proposals": 1 if worst in ("FAIL", "ANOMALY") else 0,
        "reports": {"template": {"reports": 4, "own_pass": 4, "tokens_in": 0, "tokens_out": 0}},
        "results": [{"as_of": "08:00", "verdict": worst, "arrived": 1, "expected": 1, "codes": [], "ready_at": ready}],
    }


def out(problem: bool, notice: Optional[str] = None, load: Optional[str] = None, touches: int = 0) -> Dict[str, Any]:
    return outcomes.make_entry("2026-11-12", problem, notice, load, touches, "", NOW)


class OutcomeTest(unittest.TestCase):
    def test_entry_is_validated(self) -> None:
        self.assertEqual(out(True, "07:20", "08:03", 2)["touches"], 2)
        for kwargs in (
            dict(day="12/11/2026", real_problem=True, first_notice=None, real_first_load=None, touches=0, note=""),
            dict(day="2026-11-12", real_problem=True, first_notice="7:20", real_first_load=None, touches=0, note=""),
            dict(day="2026-11-12", real_problem=True, first_notice=None, real_first_load="25:00", touches=0, note=""),
            dict(day="2026-11-12", real_problem=True, first_notice=None, real_first_load=None, touches=-1, note=""),
            dict(day="2026-11-12", real_problem=True, first_notice=None, real_first_load=None, touches=0, note="a@b.c"),
        ):
            with self.assertRaises(outcomes.OutcomeError):
                outcomes.make_entry(recorded_utc=NOW, **kwargs)  # type: ignore[arg-type]

    def test_append_only_and_latest_wins(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "o.jsonl"
            outcomes.append_entry(p, out(False))
            outcomes.append_entry(p, out(True, "07:20"))
            with open(str(p), "a", encoding="utf-8") as fh:
                fh.write("{broken\n")
            latest = outcomes.latest_by_day(p)
            lines = p.read_text(encoding="utf-8").splitlines()
        self.assertTrue(latest["2026-11-12"]["real_problem"])
        self.assertEqual(len(lines), 3)  # the earlier entry is still in the file

    def test_record_tool_refuses_a_bad_note(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            args = ["--file", str(Path(tmp) / "o.jsonl"), "--day", "2026-11-12", "--problem", "no"]
            self.assertEqual(record_outcome.main(args + ["--note", "ok"]), 0)
            self.assertEqual(record_outcome.main(args + ["--note", "x@y"]), 2)


class RefreshTest(unittest.TestCase):
    def test_saves_a_dated_copy_then_reports_unchanged_and_never_touches_the_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            src = tmp_p / "events.jsonl"
            write_events(src, make_history(date(2026, 11, 2), 1))
            before = src.read_bytes()
            dest = tmp_p / "copies"
            self.assertEqual(refresh_audit_copy.refresh(src, dest, datetime(2026, 11, 12, 12, 10, 5)), 0)
            self.assertEqual([p.name for p in dest.iterdir()], ["events_20261112_121005.jsonl"])
            self.assertEqual(refresh_audit_copy.refresh(src, dest, datetime(2026, 11, 12, 12, 20, 0)), 0)
            self.assertEqual(len(list(dest.iterdir())), 1)  # identical content: no new copy
            self.assertEqual(src.read_bytes(), before)
            write_events(src, make_history(date(2026, 11, 2), 2))
            self.assertEqual(refresh_audit_copy.refresh(src, dest, datetime(2026, 11, 13, 12, 10, 5)), 0)
            self.assertEqual(len(list(dest.iterdir())), 2)
            self.assertEqual(shadow.latest_copy(dest).name, "events_20261113_121005.jsonl")  # type: ignore[union-attr]

    def test_a_file_with_a_refused_line_is_not_saved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "events.jsonl"
            write_events(src, make_history(date(2026, 11, 2), 1), [line("2026-11-03 14:00:00", table="user@host")])
            self.assertEqual(refresh_audit_copy.refresh(src, Path(tmp) / "copies", NOW), 2)
            self.assertFalse((Path(tmp) / "copies").exists() and list((Path(tmp) / "copies").iterdir()))

    def test_missing_source_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(refresh_audit_copy.refresh(Path(tmp) / "nope.jsonl", Path(tmp) / "c", NOW), 2)

    def test_latest_copy_falls_back_to_plain_events_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(shadow.latest_copy(Path(tmp)))
            (Path(tmp) / "events.jsonl").write_text("", encoding="utf-8")
            self.assertEqual(shadow.latest_copy(Path(tmp)).name, "events.jsonl")  # type: ignore[union-attr]


class DayRunTest(unittest.TestCase):
    def build(self, tmp: Path, late: bool = False) -> Path:
        day = date(2026, 11, 9)
        events = make_history(date(2026, 11, 2), 5)
        hh = "09:30" if late else "07:30"
        from tests.test_watch import event, TABLES

        events += [event(day, hh, t) for t in TABLES]
        events.append(event(day, "12:05", "T000"))  # extends the copy so every check time is covered
        p = tmp / "events.jsonl"
        write_events(p, events)
        return p

    def test_good_day_is_complete_and_quiet(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            r = shadow_day.run_day(
                self.build(tmp_p), date(2026, 11, 9), shadow.DEFAULT_AS_OF, [TemplateWriter()], tmp_p / "s", NOW
            )
            lines = (tmp_p / "s" / "days.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertTrue(r.complete)
        self.assertEqual((r.worst, r.first_flag, r.proposals), ("PASS", None, 0))
        self.assertEqual(r.reports["template"]["reports"], 4)
        self.assertEqual(len(lines), 1)

    def test_late_day_flags_and_logs_proposals_without_carrying_out_anything(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            r = shadow_day.run_day(
                self.build(tmp_p, late=True),
                date(2026, 11, 9),
                shadow.DEFAULT_AS_OF,
                [TemplateWriter()],
                tmp_p / "s",
                NOW,
            )
            import sqlite3

            conn = sqlite3.connect(str(tmp_p / "s" / "decisions.db"))
            ops = conn.execute("SELECT COUNT(*) FROM agent_decisions WHERE actor='operator'").fetchone()[0]
            conn.close()
        self.assertIn(r.worst, ("ANOMALY", "FAIL"))
        self.assertIsNotNone(r.first_flag)
        self.assertEqual(ops, r.proposals)
        self.assertGreater(r.proposals, 0)

    def test_times_after_the_copy_ends_are_not_judged_and_the_day_is_incomplete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            p = self.build(tmp_p)
            lines = p.read_text(encoding="utf-8").splitlines()[:-1]  # drop the 12:05 event
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
            r = shadow_day.run_day(p, date(2026, 11, 9), shadow.DEFAULT_AS_OF, [TemplateWriter()], tmp_p / "s", NOW)
        self.assertFalse(r.complete)
        self.assertEqual(r.unjudged, ["08:00", "12:00"])

    def test_also_yesterday_judges_both_days_and_skips_a_day_with_no_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            p = self.build(tmp_p)
            out_dir = tmp_p / "s"
            argv = ["--events", str(p), "--out", str(out_dir), "--also-yesterday"]
            self.assertEqual(shadow_day.main(argv + ["--day", "2026-11-06"]), 0)
            self.assertEqual(shadow_day.main(argv + ["--day", "2026-11-09"]), 0)  # yesterday (11/08) has no events
            days = [json.loads(x)["day"] for x in (out_dir / "days.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(days, ["2026-11-05", "2026-11-06", "2026-11-09"])


class ScorecardTest(unittest.TestCase):
    def test_classification(self) -> None:
        alarm, quiet = rec("2026-11-12", "FAIL", "07:20"), rec("2026-11-12", "PASS", None)
        self.assertEqual(shadow.classify(alarm, out(True)), "hit")
        self.assertEqual(shadow.classify(alarm, out(False)), "false alarm")
        self.assertEqual(shadow.classify(quiet, out(True)), "miss")
        self.assertEqual(shadow.classify(quiet, out(False)), "quiet day")
        self.assertEqual(shadow.classify(quiet, None), "no outcome yet")
        self.assertEqual(shadow.classify(rec("2026-11-12", "PASS", None, complete=False), out(True)), "incomplete")

    def test_lead_time_and_avoidable_wait(self) -> None:
        row = shadow.day_row(rec("2026-11-12", "ANOMALY", "07:20", ready="07:34"), out(True, "07:50", "09:34"))
        self.assertEqual((row["lead_minutes"], row["avoidable_wait_minutes"]), (30, 120))

    def test_totals_weeks_weekend_split_and_cost(self) -> None:
        records = {
            "2026-11-09": rec("2026-11-09", "FAIL", "08:00"),  # Monday
            "2026-11-10": rec("2026-11-10", "PASS", None),
            "2026-11-11": rec("2026-11-11", "PASS", None),
            "2026-11-14": rec("2026-11-14", "FAIL", "08:00"),  # Saturday
        }
        records["2026-11-09"]["reports"]["template"].update(tokens_in=1000, tokens_out=500)
        o = {
            "2026-11-09": outcomes.make_entry("2026-11-09", False, None, None, 0, "", NOW),
            "2026-11-10": outcomes.make_entry("2026-11-10", True, "08:10", None, 2, "", NOW),
            "2026-11-11": outcomes.make_entry("2026-11-11", False, None, None, 0, "", NOW),
            "2026-11-14": outcomes.make_entry("2026-11-14", False, None, None, 1, "", NOW),
        }
        card = shadow.scorecard(records, o, price_in=2.0, price_out=4.0)
        self.assertEqual((card["false_alarms"], card["misses"], card["hits"]), (2, 1, 0))
        self.assertEqual(card["weekday_false_alarms"], 1)  # the Saturday one is counted separately
        self.assertEqual(card["human_touches"], 3)
        self.assertEqual(list(card["weeks"]), ["2026-W46"])
        self.assertAlmostEqual(card["writers"]["template"]["cost_per_day"], (1000 * 2.0 + 500 * 4.0) / 1e6 / 4)

    def test_scorecard_tool_reads_files_and_escapes_the_page(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "days.jsonl").write_text(json.dumps(rec("2026-11-12", "FAIL", "08:00")) + "\n", encoding="utf-8")
            e = outcomes.make_entry("2026-11-12", True, "08:05", None, 1, "late files", NOW)
            outcomes.append_entry(d / "outcomes.jsonl", e)
            self.assertEqual(shadow_scorecard.main(["--dir", str(d)]), 0)
            page = (d / "scorecard.html").read_text(encoding="utf-8")
        self.assertIn(">Hit<", page)
        self.assertIn("How days are scored", page)
        self.assertIn("Thu 12 Nov 2026", page)

    def test_no_days_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(shadow_scorecard.main(["--dir", tmp]), 2)


class BatTest(unittest.TestCase):
    def test_bat_uses_pushd_and_refuses_without_a_source(self) -> None:
        text = (ROOT / "tools" / "run_shadow_day.bat").read_text(encoding="utf-8")
        self.assertIn('pushd "%~dp0.."', text)
        self.assertIn("ERIC_AUDIT_SOURCE", text)
        self.assertIn("--also-yesterday", text)


if __name__ == "__main__":
    unittest.main()
