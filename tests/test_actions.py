"""Demo-mode actions: certain only when every check passes, nothing is carried out, the log and queue are safe and deduped."""

import copy
import csv
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional, Set

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_pulse import snap  # noqa: E402
from tools import pulse as run_pulse  # noqa: E402
from watch import actions  # noqa: E402
from watch import killswitch  # noqa: E402
from watch import pulse as rules  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "pulse" / "request_limit.json"
TABLE = "MDN__DEMO_LIMIT"


def limit_snap(**changes: Any) -> Dict[str, Any]:
    s = json.loads(FIXTURE.read_text(encoding="utf-8"))
    s["etl"]["last_line"] = "2026-12-03 11:00:00"  # quiet for well over 10 minutes
    for k, v in changes.items():
        s[k] = v
    return s


def propose(
    s: Dict[str, Any],
    audit_ready: Optional[Set[str]] = None,
    reloaded: Optional[Set[str]] = None,
    attempts: Optional[Dict[str, int]] = {TABLE: actions.MAX_RETRIES},  # noqa: B006 - read only
) -> Any:
    alerts = rules.judge(s, [], {})
    now = datetime.fromisoformat(s["now"])
    return actions.plan(s, alerts, now, audit_ready=audit_ready, reloaded_today=reloaded, attempts=attempts)


def hand_alert() -> Any:
    """The alert Pulse raises for the fixture, made by hand for cases where Pulse itself would no longer raise it."""
    key = "LOAD_FAILED:" + TABLE + ":2026-12-03"
    return rules.Alert(key, rules.CRITICAL, "LOADS", "Table failed to load: " + TABLE, "d", "t", "REQUEST_LIMIT")


def reload_of(props: Any) -> Any:
    return [p for p in props if p.action == actions.RELOAD][0]


def failed(p: Any) -> Set[str]:
    return {c.name for c in p.checks if c.status != actions.PASS}


class PlanTest(unittest.TestCase):
    def test_certain_when_every_check_passes(self) -> None:
        p = reload_of(propose(limit_snap(), audit_ready={TABLE}))
        self.assertTrue(p.certain)
        self.assertEqual(p.status, "would reload (demo)")
        self.assertEqual(len(p.checks), 6)

    def test_unknown_audit_is_not_certain(self) -> None:
        p = reload_of(propose(limit_snap()))
        self.assertFalse(p.certain)
        self.assertEqual(failed(p), {"file complete in the audit"})
        self.assertIn("would propose and wait", p.status)

    def test_file_not_complete_is_not_certain(self) -> None:
        p = reload_of(propose(limit_snap(), audit_ready=set()))
        self.assertEqual(failed(p), {"file complete in the audit"})

    def test_other_cause_is_not_certain(self) -> None:
        s = limit_snap()
        s["etl"]["failed"][0]["cause"] = "OTHER"
        p = reload_of(propose(s, audit_ready={TABLE}))
        self.assertEqual(failed(p), {"cause is REQUEST_LIMIT"})

    def test_busy_etl_is_not_certain(self) -> None:
        s = limit_snap()
        s["etl"]["last_line"] = "2026-12-03 12:35:00"  # 5 minutes before now
        self.assertEqual(failed(reload_of(propose(s, audit_ready={TABLE}))), {"no other load running"})
        s2 = limit_snap(lock={"present": True, "readable": True})
        self.assertEqual(failed(reload_of(propose(s2, audit_ready={TABLE}))), {"no other load running"})

    def test_unknown_or_retries_not_all_used_are_not_certain(self) -> None:
        p = reload_of(propose(limit_snap(), audit_ready={TABLE}, attempts=None))
        self.assertEqual(failed(p), {"all retries used"})
        self.assertFalse(p.certain)
        p = reload_of(propose(limit_snap(), audit_ready={TABLE}, attempts={TABLE: 2}))
        self.assertEqual(failed(p), {"all retries used"})
        self.assertIn("2 of 3 used", [c.detail for c in p.checks if c.name == "all retries used"][0])
        self.assertFalse(p.certain)

    def test_all_retries_used_is_certain(self) -> None:
        p = reload_of(propose(limit_snap(), audit_ready={TABLE}, attempts={TABLE: actions.MAX_RETRIES}))
        self.assertTrue(p.certain)
        self.assertIn("3 of 3 used", [c.detail for c in p.checks if c.name == "all retries used"][0])

    def test_second_reload_in_a_day_is_not_certain(self) -> None:
        p = reload_of(propose(limit_snap(), audit_ready={TABLE}, reloaded={TABLE}))
        self.assertEqual(failed(p), {"at most one reload per table per day"})

    def test_already_reloaded_by_the_etl_is_not_certain(self) -> None:
        s = limit_snap()
        s["etl"]["loaded"].append(
            {"table": TABLE, "ts": "2026-12-03 08:21:00", "src": 5, "stg": 5, "final": 5, "bad": 0}
        )
        props = actions.plan(
            s,
            [hand_alert()],
            datetime.fromisoformat(s["now"]),
            audit_ready={TABLE},
            attempts={TABLE: actions.MAX_RETRIES},
        )
        self.assertEqual(failed(reload_of(props)), {"not already reloaded since the failure"})

    def test_unreadable_log_is_not_certain(self) -> None:
        s = limit_snap()
        s["etl"]["readable"] = False
        props = actions.plan(
            s,
            [hand_alert()],
            datetime.fromisoformat(s["now"]),
            audit_ready={TABLE},
            attempts={TABLE: actions.MAX_RETRIES},
        )
        p = reload_of(props)
        self.assertFalse(p.certain)
        self.assertIn("unknown", {c.status for c in p.checks})

    def test_tracker_row_for_critical_only(self) -> None:
        props = propose(limit_snap())
        rows = [p for p in props if p.action == actions.TRACKER]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].row["status"], "draft")
        self.assertEqual(rows[0].row["tables"], TABLE)
        warn_only = propose(snap())  # an all-quiet snapshot has no CRITICAL
        self.assertEqual([p for p in warn_only if p.action == actions.TRACKER], [])


class RecordTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        self.now = datetime(2026, 12, 3, 12, 40)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_log_and_queue_written_once_then_deduped(self) -> None:
        props = propose(limit_snap())
        first = actions.record(self.out, props, self.now)
        self.assertEqual(first, 2)  # the reload proposal and the tracker draft
        self.assertEqual(actions.record(self.out, props, self.now), 0)
        lines = (self.out / actions.LOG_NAME).read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(all(json.loads(x)["mode"] == "demo" for x in lines))
        with open(str(self.out / actions.QUEUE_NAME), encoding="utf-8", newline="") as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(rows[0], actions.QUEUE_COLUMNS)
        self.assertEqual(len(rows), 2)

    def test_a_change_in_certainty_is_logged_again(self) -> None:
        actions.record(self.out, propose(limit_snap()), self.now)
        later = propose(limit_snap(), audit_ready={TABLE})
        self.assertEqual(
            actions.record(self.out, later, self.now), 1
        )  # the reload line only; the draft is already queued

    def test_a_spreadsheet_formula_is_not_written_as_one(self) -> None:
        s = limit_snap()
        s["etl"]["failed"][0]["table"] = "=cmd|x"
        actions.record(self.out, propose(s), self.now)
        text = (self.out / actions.QUEUE_NAME).read_text(encoding="utf-8")
        self.assertNotIn(",=cmd", text)
        self.assertIn("'=cmd", text)

    def test_nothing_real_was_recorded_as_executed(self) -> None:
        actions.record(self.out, propose(limit_snap(), audit_ready={TABLE}), self.now)
        self.assertEqual(actions.reloaded_today_from_log(self.out, "2026-12-03"), set())


class NothingRunsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_carry_out_asks_the_kill_switch_first(self) -> None:
        p = reload_of(propose(limit_snap(), audit_ready={TABLE}))
        killswitch.set_stopped(self.root, True, "test", env={})
        with self.assertRaises(killswitch.KillSwitchOn):
            actions.carry_out(self.root, p, {})
        killswitch.set_stopped(self.root, False, env={})
        with self.assertRaises(actions.ActionsNotEnabled):
            actions.carry_out(self.root, p, {})

    def test_module_has_no_way_to_act(self) -> None:
        src = Path(actions.__file__).read_text(encoding="utf-8")
        for word in ("subprocess", "os.system", "socket", "urllib", "sqlite3", "pyodbc", "shutil", "requests"):
            self.assertNotIn(word, src)

    def test_pulse_run_writes_the_log_and_the_page_says_demo(self) -> None:
        s = limit_snap()
        buf = io.StringIO()
        with redirect_stdout(buf):
            run_pulse.run(self.root, copy.deepcopy(s), None, lambda *a, **k: "x")
        out = self.root / "sandbox" / "pulse"
        self.assertTrue((out / actions.LOG_NAME).exists())
        self.assertTrue((out / actions.QUEUE_NAME).exists())
        page = (out / "control_room.html").read_text(encoding="utf-8")
        self.assertIn("What ERIC would do (demo mode)", page)
        self.assertIn("Reload " + TABLE, page)
        self.assertNotIn("<script", page.lower())


if __name__ == "__main__":
    unittest.main()
