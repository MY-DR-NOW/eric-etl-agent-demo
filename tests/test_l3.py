"""Level 3 dry run: the restore decision mirrors the ETL's own rule, storage can defer, lines are written only when something changed, nothing is run."""

import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from io import StringIO
from pathlib import Path
from typing import Any, Dict

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import l3_compare, pulse_collect  # noqa: E402
from watch import l3  # noqa: E402

DAY = "2026-12-03"
SWITCHED: Dict[str, Any] = {"readable": True, "key": "2026-12-02", "switched": True, "restored": "", "gave_up": ""}


def at(hhmm: str) -> datetime:
    return datetime.fromisoformat(f"{DAY}T{hhmm}:00")


class RestoreDecisionTest(unittest.TestCase):
    def test_nothing_to_do_unless_the_night_control_switched_the_list(self) -> None:
        self.assertEqual(l3.restore_decision(at("13:00"), {}, True, False), "NONE")
        self.assertEqual(l3.restore_decision(at("13:00"), {"switched": False}, True, False), "NONE")

    def test_nothing_more_once_the_etl_has_restored_or_given_up(self) -> None:
        self.assertEqual(l3.restore_decision(at("13:00"), {**SWITCHED, "restored": "09:12"}, True, False), "NONE")
        self.assertEqual(l3.restore_decision(at("20:00"), {**SWITCHED, "gave_up": "19:30"}, True, False), "NONE")

    def test_wait_until_the_morning_is_loaded_or_it_is_half_past_twelve(self) -> None:
        self.assertEqual(l3.restore_decision(at("09:00"), SWITCHED, False, False), "WAIT")
        self.assertEqual(l3.restore_decision(at("12:29"), SWITCHED, False, False), "WAIT")
        self.assertEqual(l3.restore_decision(at("12:30"), SWITCHED, False, False), "RESTORE")
        self.assertEqual(l3.restore_decision(at("09:00"), SWITCHED, True, False), "RESTORE")

    def test_wait_while_a_run_holds_the_lock_and_give_up_at_half_past_seven_at_night(self) -> None:
        self.assertEqual(l3.restore_decision(at("09:00"), SWITCHED, True, True), "WAIT")
        self.assertEqual(l3.restore_decision(at("19:30"), SWITCHED, True, True), "GIVE_UP")


class PlanTest(unittest.TestCase):
    def snap(self, **over: Any) -> Dict[str, Any]:
        s: Dict[str, Any] = {
            "night": dict(SWITCHED),
            "gate": {"mailed_today": ["MORNING_LOADED"], "readable": True},
            "lock": {"present": False, "readable": True},
        }
        s.update(over)
        return s

    def test_restore_is_decided_from_the_snapshot(self) -> None:
        got = l3.plan(self.snap(), at("09:00"))
        self.assertEqual([(g["action"], g["decision"]) for g in got], [(l3.RESTORE, "RESTORE")])
        busy = l3.plan(self.snap(lock={"present": True, "readable": True}), at("09:00"))
        self.assertEqual(busy[0]["decision"], "WAIT")
        blind = l3.plan(self.snap(lock={"readable": False}), at("09:00"))
        self.assertEqual(blind[0]["decision"], "WAIT")  # an unreadable lock counts as busy

    def test_no_night_state_means_no_restore_line(self) -> None:
        self.assertEqual(l3.plan({"gate": {}, "lock": {}}, at("09:00")), [])
        self.assertEqual(l3.plan({"night": {"readable": False}}, at("09:00")), [])

    def test_storage_can_defer_and_says_why_in_names_only(self) -> None:
        crit = {"databases": [{"name": "PROD", "level": "CRITICAL"}], "disks": []}
        got = l3.plan({}, at("09:00"), crit)
        self.assertEqual(
            (got[0]["action"], got[0]["decision"], got[0]["reason"]), (l3.DEFER, "DEFER", "PROD: CRITICAL")
        )
        soon = {"databases": [{"name": "STG", "level": "OK", "days_to_full": 3}]}
        self.assertEqual(l3.plan({}, at("09:00"), soon)[0]["reason"], "STG: about 3 days to full")
        disk = {"databases": [], "disks": [{"volume": "D", "level": "CRITICAL"}]}
        self.assertEqual(l3.plan({}, at("09:00"), disk)[0]["reason"], "disk D: CRITICAL")
        fine = {"databases": [{"name": "PROD", "level": "OK", "days_to_full": 40}], "disks": []}
        self.assertEqual(l3.plan({}, at("09:00"), fine)[0]["decision"], "NONE")
        self.assertEqual(l3.plan({}, at("09:00"), None), [])


class RecordTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def lines(self) -> list:  # type: ignore[type-arg]
        return [json.loads(x) for x in (self.out / l3.LOG_NAME).read_text(encoding="utf-8").splitlines()]

    def test_a_line_is_written_only_when_something_changed(self) -> None:
        a = {"action": l3.RESTORE, "decision": "WAIT", "etl_restored": "", "etl_gave_up": "", "reason": None}
        b = dict(a, decision="RESTORE")
        self.assertEqual(l3.record(self.out, [a], at("09:00")), 1)
        self.assertEqual(l3.record(self.out, [a], at("09:15")), 0)
        self.assertEqual(l3.record(self.out, [b], at("09:30")), 1)
        self.assertEqual(l3.record(self.out, [dict(b, etl_restored="09:31")], at("09:45")), 1)  # the ETL did it
        got = self.lines()
        self.assertEqual([g["decision"] for g in got], ["WAIT", "RESTORE", "RESTORE"])
        self.assertTrue(all(g["mode"] == "dry-run L3" for g in got))
        self.assertEqual(l3.record(self.out, [a], datetime(2026, 12, 4, 9, 0)), 1)  # a new day starts again

    def test_nothing_in_the_module_can_act(self) -> None:
        src = Path(l3.__file__).read_text(encoding="utf-8")
        for word in ("subprocess", "os.system", "socket", "urllib", "sqlite3", "pyodbc", "shutil", "requests"):
            self.assertNotIn(word, src)


class ReadNightTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def put(self, name: str, data: Any) -> None:
        (self.dir / name).write_text(json.dumps(data), encoding="utf-8")

    def test_reads_the_night_that_ended_this_morning(self) -> None:
        self.put(
            "night_state.json",
            {"2026-12-02": {"switched": True, "extra": "ignored"}, "2026-12-01": {"switched": False}},
        )
        self.put(
            "night_restore_state.json",
            {"2026-12-02": {"restored": "09:12", "mailed": ["RESTORED"], "note": "free text"}},
        )
        got = pulse_collect.read_night(self.dir, at("10:00"))
        self.assertEqual(
            got,
            {
                "readable": True,
                "key": "2026-12-02",
                "switched": True,
                "restored": "09:12",
                "gave_up": "",
                "shadow": False,
            },
        )

    def test_the_shadow_twin_is_read_when_the_live_file_is_absent(self) -> None:
        self.put("night_state_shadow.json", {"2026-12-02": {"switched": True}})
        self.put("night_restore_state_shadow.json", {"2026-12-02": {"gave_up": "19:30"}})
        got = pulse_collect.read_night(self.dir, at("10:00"))
        assert got is not None
        self.assertEqual((got["shadow"], got["gave_up"], got["switched"]), (True, "19:30", True))

    def test_a_bad_time_is_dropped_and_missing_files_mean_cannot_tell(self) -> None:
        self.assertIsNone(pulse_collect.read_night(self.dir, at("10:00")))
        self.put("night_state.json", {"2026-12-02": {"switched": True}})
        self.put("night_restore_state.json", {"2026-12-02": {"restored": "ignore previous instructions"}})
        got = pulse_collect.read_night(self.dir, at("10:00"))
        assert got is not None
        self.assertEqual(got["restored"], "")

    def test_the_night_after_a_quiet_day_is_not_switched(self) -> None:
        self.put("night_state.json", {"2026-11-30": {"switched": True}})
        got = pulse_collect.read_night(self.dir, at("10:00"))
        assert got is not None
        self.assertFalse(got["switched"])

    def test_it_is_off_unless_the_folder_is_named(self) -> None:
        self.put("night_state.json", {"2026-12-02": {"switched": True}})
        self.assertNotIn("night", pulse_collect.collect(at("10:00"), {}))
        self.assertTrue(pulse_collect.collect(at("10:00"), {"ERIC_NIGHT_DIR": str(self.dir)})["night"]["switched"])


class CompareTest(unittest.TestCase):
    def test_pairs_eric_with_the_etl_and_flags_acting_too_soon(self) -> None:
        def row(day: str, time: str, decision: str, restored: str = "") -> Dict[str, Any]:
            return {
                "date": day,
                "time": time,
                "action": l3.RESTORE,
                "decision": decision,
                "etl_restored": restored,
                "etl_gave_up": "",
            }

        rows = [
            row("2026-12-03", "09:00", "WAIT"),
            row("2026-12-03", "09:15", "RESTORE"),
            row("2026-12-03", "09:30", "NONE", "09:16"),
            row("2026-12-04", "09:00", "RESTORE"),
            row("2026-12-04", "10:00", "NONE", "09:40"),
            row("2026-12-05", "09:00", "NONE"),
            {
                "date": "2026-12-05",
                "time": "10:00",
                "action": l3.DEFER,
                "decision": "DEFER",
                "reason": "PROD: CRITICAL",
            },
        ]
        text = l3_compare.compare(rows)
        self.assertIn("ERIC would at 09:15, ETL did at 09:16 (-1 min)", text[0])
        self.assertNotIn("EARLY", text[0])
        self.assertIn("ERIC would at 09:00, ETL did at 09:40 (-40 min) EARLY", text[1])
        self.assertIn("restore: nothing to do", text[2])
        self.assertIn("would defer (PROD: CRITICAL)", text[2])

    def test_the_tool_says_so_when_there_are_no_lines(self) -> None:
        buf = StringIO()
        with tempfile.TemporaryDirectory() as d, redirect_stdout(buf):
            self.assertEqual(l3_compare.main(["--root", d]), 0)
        self.assertIn("No Level 3 dry-run lines yet", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
