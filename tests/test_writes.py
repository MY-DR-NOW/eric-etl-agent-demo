"""The write path with a fake database connection: every gate must be open, one fixed statement, exactly one row, full log, no leaks."""

import json
import re
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_actions import TABLE, limit_snap, propose  # noqa: E402
from watch import actions, approval_queue as q, killswitch, writes  # noqa: E402

NOW = datetime(2026, 12, 3, 12, 40)
KEY = f"LOAD_FAILED:{TABLE}:2026-12-03"
OPEN_ENV = {"ERIC_WRITES": "on", "ERIC_TARGET_ENV": "DEV", "ERIC_WRITE_CONN_DEV": "placeholder"}
SECRET_TEXT = "host-abc.example.test secret-signin"


class FakeCursor:
    def __init__(self, conn: "FakeConn") -> None:
        self.conn = conn
        self.rowcount = 0
        self._rows: List[Tuple[Any, ...]] = []

    def execute(self, sql: str, params: Tuple[Any, ...] = ()) -> None:
        self.conn.statements.append((sql, tuple(params)))
        if sql == writes.SQL_READ:
            self._rows = self.conn.rows
        elif sql == writes.SQL_RESET:
            self.rowcount = self.conn.reset_rowcount
        else:
            raise AssertionError("a statement outside the allow-list was run: " + sql)

    def fetchall(self) -> List[Tuple[Any, ...]]:
        return self._rows


class FakeConn:
    def __init__(self, rows: Optional[List[Tuple[Any, ...]]] = None, reset_rowcount: int = 1) -> None:
        self.rows = [("PATIENT_MEASURE_2026_12_03.txt", 3)] if rows is None else rows  # 3 = all retries used
        self.reset_rowcount = reset_rowcount
        self.statements: List[Tuple[str, Tuple[Any, ...]]] = []
        self.committed = self.rolled_back = self.closed = False

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        self.closed = True


class WritesTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.approval = self.root / "write-approvals.txt"
        self.approval.write_text("APPROVED DEV REGISTRY_RESET 2026-12-29 Amaan\n", encoding="utf-8")
        self.opened: List[FakeConn] = []

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def connector(self, conn: Optional[FakeConn] = None) -> Any:
        c = conn or FakeConn()

        def connect(env_name: str, environ: Any) -> FakeConn:
            self.opened.append(c)
            return c

        return connect

    def approved(self, env: str = "DEV", approvers: Tuple[str, ...] = ("Amaan",)) -> str:
        props = propose(limit_snap(), audit_ready={TABLE})
        q.sync(self.root, props, env, NOW)
        pid = [e.id for e in q.entries(self.root, NOW) if e.action == "REGISTRY_RESET"][0]
        for who in approvers:
            q.approve(self.root, pid, who, NOW)
        return pid

    def good_recheck(self) -> Any:
        return writes.recheck_from_snapshot(limit_snap(), NOW, {TABLE}, set())

    def run_it(self, pid: str, conn: Optional[FakeConn] = None, **kw: Any) -> writes.Result:
        args: Dict[str, Any] = dict(
            recheck=self.good_recheck(), environ=OPEN_ENV, connect=self.connector(conn), approval_path=self.approval
        )
        args.update(kw)
        return writes.execute(self.root, pid, NOW, **args)

    def log(self) -> List[Dict[str, Any]]:
        p = writes.log_path(self.root)
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


class GateTest(WritesTestBase):
    def test_everything_is_closed_by_default(self) -> None:
        closed = writes.closed_gates(self.root, writes.target_env({}), NOW, {}, self.root / "missing.txt")
        self.assertIn("writes are switched off", closed)
        self.assertIn("the environment is not DEV or PROD", closed)

    def test_all_gates_open_means_an_empty_list(self) -> None:
        self.assertEqual(writes.closed_gates(self.root, "DEV", NOW, OPEN_ENV, self.approval), [])

    def test_each_gate_closes_on_its_own(self) -> None:
        def closed(env: Dict[str, str], approval: Path, env_name: str = "DEV") -> List[str]:
            return writes.closed_gates(self.root, env_name, NOW, env, approval)

        self.assertEqual(closed({**OPEN_ENV, "ERIC_WRITES": "off"}, self.approval), ["writes are switched off"])
        self.assertEqual(
            closed({**OPEN_ENV, "ERIC_WRITE_CONN_DEV": " "}, self.approval),
            ["no connection is set for the environment"],
        )
        self.assertEqual(
            closed(OPEN_ENV, self.root / "none.txt"), ["no written approval for this action and environment"]
        )
        self.assertEqual(closed({**OPEN_ENV, "ERIC_KILL": "1"}, self.approval), ["kill switch is on"])
        self.assertEqual(closed(OPEN_ENV, self.approval, "DEMO"), ["the environment is not DEV or PROD"])

    def test_a_written_approval_names_one_environment_and_one_action(self) -> None:
        self.approval.write_text(
            "APPROVED PROD REGISTRY_RESET 2026-12-29 x\nAPPROVED DEV OTHER_ACTION x\nnotes APPROVED DEV REGISTRY_RESET\n",
            encoding="utf-8",
        )
        self.assertEqual(writes.written_approvals(self.approval), {("PROD", "REGISTRY_RESET"), ("DEV", "OTHER_ACTION")})
        self.assertIn(
            "no written approval for this action and environment",
            writes.closed_gates(self.root, "DEV", NOW, OPEN_ENV, self.approval),
        )

    def test_a_failure_stops_all_writes_for_the_day(self) -> None:
        pid = self.approved()
        self.run_it(pid, FakeConn(reset_rowcount=0))
        self.assertIn(
            "a write failed earlier today", writes.closed_gates(self.root, "DEV", NOW, OPEN_ENV, self.approval)
        )
        self.assertNotIn(
            "a write failed earlier today",
            writes.closed_gates(self.root, "DEV", NOW + timedelta(days=1), OPEN_ENV, self.approval),
        )

    def test_the_demo_environment_is_the_default_and_unknown_names_fall_back(self) -> None:
        self.assertEqual(writes.target_env({}), "DEMO")
        self.assertEqual(writes.target_env({"ERIC_TARGET_ENV": "prod"}), "PROD")
        self.assertEqual(writes.target_env({"ERIC_TARGET_ENV": "live"}), "DEMO")


class DevTargetTest(WritesTestBase):
    """DEV is a write target so the rehearsal runs ERIC's own code, not hand SQL."""

    ENV = {"ERIC_WRITES": "on", "ERIC_TARGET_ENV": "DEV", "ERIC_WRITE_CONN_DEV": "placeholder"}

    def test_dev_needs_its_own_written_approval_line(self) -> None:
        self.approval.write_text("APPROVED PROD REGISTRY_RESET 2026-12-29 Amaan\n", encoding="utf-8")  # names PROD only
        self.assertIn(
            "no written approval for this action and environment",
            writes.closed_gates(self.root, "DEV", NOW, self.ENV, self.approval),
        )
        self.approval.write_text("APPROVED DEV REGISTRY_RESET 2026-12-29 Amaan\n", encoding="utf-8")
        self.assertEqual(writes.closed_gates(self.root, "DEV", NOW, self.ENV, self.approval), [])

    def test_a_dev_write_needs_one_approver_and_runs_the_same_fixed_statements(self) -> None:
        self.approval.write_text("APPROVED DEV REGISTRY_RESET 2026-12-29 Amaan\n", encoding="utf-8")
        pid = self.approved("DEV", ("Amaan",))
        conn = FakeConn()
        res = self.run_it(pid, conn, environ=self.ENV)
        self.assertTrue(res.ok, res.detail)
        self.assertEqual([s[0] for s in conn.statements], [writes.SQL_READ, writes.SQL_RESET])
        self.assertEqual(self.log()[-1]["env"], "DEV")


class CopyAgeTest(unittest.TestCase):
    """A share copy of the check (not taken just now) must be recent, or the write is refused."""

    def check(self, minutes_old: int, limit: int = 6) -> List[str]:
        later = NOW + timedelta(minutes=minutes_old)
        run = writes.recheck_from_snapshot(limit_snap(), later, {TABLE}, set(), None, limit)
        checks = run(approval_queue_entry(), {TABLE: 3})
        return [c.name for c in checks if c.status != actions.PASS]

    def test_a_recent_copy_passes_and_an_old_one_fails(self) -> None:
        self.assertEqual(self.check(0), [])
        self.assertEqual(self.check(5), [])
        self.assertEqual(self.check(7), ["the check is recent"])
        self.assertEqual(self.check(60), ["the check is recent"])

    def test_a_copy_from_the_future_or_with_no_time_is_not_trusted(self) -> None:
        self.assertEqual(self.check(-30), ["the check is recent"])
        snap = limit_snap()
        del snap["now"]
        run = writes.recheck_from_snapshot(snap, NOW, {TABLE}, set(), None, 6)
        self.assertEqual([c.name for c in run(approval_queue_entry(), {TABLE: 3})], ["the check is recent"])

    def test_without_a_limit_the_age_is_not_asked(self) -> None:
        run = writes.recheck_from_snapshot(limit_snap(), NOW + timedelta(hours=3), {TABLE}, set())
        self.assertTrue(all(c.status == actions.PASS for c in run(approval_queue_entry(), {TABLE: 3})))


class ExecuteTest(WritesTestBase):
    def test_the_happy_path_runs_one_fixed_statement_and_logs_it(self) -> None:
        pid = self.approved()
        conn = FakeConn()
        res = self.run_it(pid, conn)
        self.assertTrue(res.ok, res.detail)
        self.assertEqual([s[0] for s in conn.statements], [writes.SQL_READ, writes.SQL_RESET])
        self.assertEqual(conn.statements[0][1], (TABLE,))
        self.assertEqual(conn.statements[1][1], ("PATIENT_MEASURE_2026_12_03.txt",))
        self.assertTrue(conn.committed)
        self.assertTrue(conn.closed)
        self.assertEqual([r["phase"] for r in self.log()], ["intent", "result"])
        last = self.log()[-1]
        self.assertEqual(
            (last["status"], last["rows"], last["was_attempts"], last["approvers"]), ("done", 1, 3, ["Amaan"])
        )
        self.assertEqual(q.get(self.root, pid, NOW).status, q.EXECUTED)  # type: ignore[union-attr]
        self.assertEqual(writes.executed_tables(self.root, "2026-12-03"), {TABLE})
        again = self.run_it(pid)
        self.assertEqual(again.status, "refused")  # it can not run twice

    def test_the_kill_switch_stops_it_before_anything_else(self) -> None:
        pid = self.approved()
        killswitch.set_stopped(self.root, True, "test", env={})
        with self.assertRaises(killswitch.KillSwitchOn):
            self.run_it(pid)
        self.assertEqual(self.opened, [])
        self.assertEqual(self.log(), [])

    def test_a_closed_gate_does_nothing_and_says_why(self) -> None:
        pid = self.approved()
        res = self.run_it(pid, environ={**OPEN_ENV, "ERIC_WRITES": ""})
        self.assertEqual(res.status, "closed")
        self.assertIn("writes are switched off", res.detail)
        self.assertEqual(self.opened, [])
        self.assertEqual(self.log(), [])
        self.assertEqual(q.get(self.root, pid, NOW).status, q.APPROVED)  # type: ignore[union-attr]  # still waiting

    def test_prod_needs_two_different_approvers(self) -> None:
        env = {**OPEN_ENV, "ERIC_TARGET_ENV": "PROD", "ERIC_WRITE_CONN_PROD": "placeholder"}
        self.approval.write_text("APPROVED PROD REGISTRY_RESET 2026-12-29 Amaan, Vaibhavi\n", encoding="utf-8")
        pid = self.approved("PROD", ("Amaan",))
        res = self.run_it(pid, environ=env)
        self.assertEqual((res.status, res.detail), ("refused", "the proposal is pending"))
        q.approve(self.root, pid, "Vaibhavi", NOW)
        res = self.run_it(pid, environ=env)
        self.assertTrue(res.ok, res.detail)
        self.assertEqual(self.log()[-1]["approvers"], ["Amaan", "Vaibhavi"])

    def test_an_unapproved_proposal_is_refused(self) -> None:
        pid = self.approved(approvers=())
        res = self.run_it(pid)
        self.assertEqual((res.status, res.detail), ("refused", "the proposal is pending"))
        self.assertEqual(self.opened, [])

    def test_an_expired_approval_is_refused(self) -> None:
        pid = self.approved()
        late = writes.execute(
            self.root, pid, NOW + timedelta(hours=5), self.good_recheck(), OPEN_ENV, self.connector(), self.approval
        )
        self.assertEqual((late.status, late.detail), ("refused", "the proposal is expired"))
        self.assertEqual(self.opened, [])

    def test_a_demo_install_never_writes(self) -> None:
        pid = self.approved("DEMO")
        res = self.run_it(pid, environ={**OPEN_ENV, "ERIC_TARGET_ENV": "DEMO"})
        self.assertEqual(res.status, "closed")
        self.assertIn("the environment is not DEV or PROD", res.detail)
        self.assertEqual(self.opened, [])

    def test_a_proposal_for_another_environment_is_refused(self) -> None:
        pid = self.approved("PROD", ("Amaan", "Vaibhavi"))
        res = self.run_it(pid)  # this install is DEV
        self.assertEqual((res.status, res.detail), ("refused", "the proposal was made for another environment"))

    def test_a_tampered_proposal_no_longer_matches_its_hash(self) -> None:
        pid = self.approved()
        path = q.queue_path(self.root)
        text = path.read_text(encoding="utf-8").replace(f'"table": "{TABLE}"', '"table": "OTHER_TABLE"')
        path.write_text(text, encoding="utf-8")
        res = self.run_it(pid)
        self.assertEqual((res.status, res.detail), ("refused", "the proposal no longer matches its hash"))
        self.assertEqual(self.opened, [])

    def test_a_tracker_draft_is_not_a_write(self) -> None:
        q.sync(self.root, propose(limit_snap(), audit_ready={TABLE}), "DEV", NOW)
        tracker = [e for e in q.entries(self.root, NOW) if e.action == "OPEN_TRACKER_ROW"][0]
        q.approve(self.root, tracker.id, "Amaan", NOW)
        self.assertEqual(self.run_it(tracker.id).detail, "this action is not a write")

    def test_it_needs_a_fresh_check(self) -> None:
        pid = self.approved()
        res = writes.execute(self.root, pid, NOW, None, OPEN_ENV, self.connector(), self.approval)
        self.assertEqual((res.status, res.detail), ("refused", "no fresh check is available"))
        self.assertEqual(self.opened, [])

    def test_zero_or_two_failed_files_for_the_table_is_refused_and_rolled_back(self) -> None:
        for rows in ([], [("A.txt", 0), ("B.txt", 0)]):
            with self.subTest(rows=len(rows)):
                conn = FakeConn(rows)
                res = self.run_it(self.approved(), conn)
                self.assertEqual(res.status, "refused")
                self.assertTrue(conn.rolled_back)
                self.assertEqual([s[0] for s in conn.statements], [writes.SQL_READ])  # the update never ran

    def test_retries_not_all_used_stops_it(self) -> None:
        conn = FakeConn([("F.txt", 2)])
        res = self.run_it(self.approved(), conn)
        self.assertEqual(res.status, "refused")
        self.assertIn("all retries used", res.detail)
        self.assertNotIn(writes.SQL_RESET, [s[0] for s in conn.statements])

    def test_a_check_that_no_longer_passes_stops_it(self) -> None:
        busy = limit_snap()
        busy["lock"] = dict(busy.get("lock") or {}, present=True)
        res = self.run_it(self.approved(), recheck=writes.recheck_from_snapshot(busy, NOW, {TABLE}, set()))
        self.assertEqual(res.status, "refused")
        self.assertIn("no other load running", res.detail)

    def test_a_cleared_alert_stops_it(self) -> None:
        clear = limit_snap()
        clear["etl"] = dict(clear["etl"], failed=[])
        res = self.run_it(self.approved(), recheck=writes.recheck_from_snapshot(clear, NOW, {TABLE}, set()))
        self.assertEqual(res.status, "refused")
        self.assertIn("the alert is still open", res.detail)

    def test_an_unknown_input_stops_it(self) -> None:
        res = self.run_it(self.approved(), recheck=writes.recheck_from_snapshot(limit_snap(), NOW, None, set()))
        self.assertEqual(res.status, "refused")
        self.assertIn("file complete in the audit", res.detail)

    def test_the_update_must_change_exactly_one_row(self) -> None:
        for n in (0, 2):
            with self.subTest(rows=n):
                self.tearDown()
                self.setUp()
                conn = FakeConn(reset_rowcount=n)
                res = self.run_it(self.approved(), conn)
                self.assertEqual(res.status, "failed")
                self.assertTrue(conn.rolled_back)
                self.assertFalse(conn.committed)

    def test_a_database_error_is_logged_by_type_only(self) -> None:
        def boom(env_name: str, environ: Any) -> Any:
            raise RuntimeError(SECRET_TEXT)

        pid = self.approved()
        res = self.run_it(pid, connect=boom)
        self.assertEqual((res.status, res.detail), ("failed", "error: RuntimeError"))
        blob = writes.log_path(self.root).read_text(encoding="utf-8") + q.queue_path(self.root).read_text(
            encoding="utf-8"
        )
        self.assertNotIn("host-abc", blob)
        self.assertNotIn("secret-signin", blob)
        self.assertEqual(q.get(self.root, pid, NOW).status, q.FAILED)  # type: ignore[union-attr]

    def test_a_rolled_back_failure_is_still_closed_cleanly(self) -> None:
        class BadRollback(FakeConn):
            def rollback(self) -> None:
                raise RuntimeError(SECRET_TEXT)

        res = self.run_it(self.approved(), BadRollback(reset_rowcount=0))
        self.assertEqual(res.status, "failed")

    def test_the_log_holds_names_labels_times_and_counts_only(self) -> None:
        self.run_it(self.approved())
        for rec in self.log():
            self.assertLessEqual(
                set(rec),
                {
                    "id",
                    "action",
                    "env",
                    "table",
                    "approvers",
                    "phase",
                    "at",
                    "status",
                    "detail",
                    "rows",
                    "file",
                    "was_attempts",
                },
            )


class RecheckTest(unittest.TestCase):
    def test_a_good_fresh_check_passes_with_the_attempt_count_read_from_the_registry(self) -> None:
        entry = approval_queue_entry()
        checks = writes.recheck_from_snapshot(limit_snap(), NOW, {TABLE}, set())(entry, {TABLE: 3})
        self.assertTrue(all(c.status == actions.PASS for c in checks), [(c.name, c.status) for c in checks])
        self.assertEqual(len(checks), 6)

    def test_attempts_below_the_limit_fail_the_retry_check(self) -> None:
        checks = writes.recheck_from_snapshot(limit_snap(), NOW, {TABLE}, set())(approval_queue_entry(), {TABLE: 2})
        self.assertEqual([c.name for c in checks if c.status != actions.PASS], ["all retries used"])

    def test_a_reload_already_done_today_fails(self) -> None:
        checks = writes.recheck_from_snapshot(limit_snap(), NOW, {TABLE}, {TABLE})(approval_queue_entry(), {TABLE: 3})
        self.assertIn("at most one reload per table per day", [c.name for c in checks if c.status != actions.PASS])


def approval_queue_entry() -> q.Entry:
    return q.Entry(
        q.proposal_id("REGISTRY_RESET", "DEV", TABLE, KEY, "2026-12-03"),
        "REGISTRY_RESET",
        "DEV",
        TABLE,
        KEY,
        "2026-12-03",
        "t",
        True,
        [],
        1,
        NOW.isoformat(),
        (NOW + timedelta(hours=4)).isoformat(),
    )


class ModuleShapeTest(unittest.TestCase):
    def test_only_two_fixed_statements_are_ever_run(self) -> None:
        src = Path(writes.__file__).read_text(encoding="utf-8")
        calls = re.findall(r"cur\.execute\(([^,)]+)", src)
        self.assertEqual(sorted(calls), ["SQL_READ", "SQL_RESET"])
        for stmt in (writes.SQL_READ, writes.SQL_RESET):
            self.assertNotIn("{", stmt)
            self.assertEqual(stmt.count("?"), 1)  # values are parameters

    def test_the_demo_actions_module_still_has_no_way_to_act(self) -> None:
        src = Path(actions.__file__).read_text(encoding="utf-8")
        for word in ("subprocess", "os.system", "socket", "urllib", "sqlite3", "pyodbc", "shutil", "requests"):
            self.assertNotIn(word, src)

    def test_a_connection_is_never_opened_by_importing_or_by_default(self) -> None:
        src = Path(writes.__file__).read_text(encoding="utf-8")
        self.assertEqual(src.count('import_module("pyodbc")'), 1)  # lazy, only inside default_connect
        self.assertNotIn("import pyodbc", src)


if __name__ == "__main__":
    unittest.main()
