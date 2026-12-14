"""The two optional reload inputs on the VM: audit stages and registry attempts. Both are off by default and never break the snapshot."""

import json
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import pulse_collect  # noqa: E402

DAY = date(2026, 12, 3)
KEY = "a" * 64


def line(table: str, status: str, size: Optional[int], utc: str = "2026-12-03 18:00:00") -> str:
    return json.dumps(
        {
            "event_utc": utc,
            "table_name": table,
            "file_name": table + "_2026_12_03.txt",
            "stage": "COPY",
            "status": status,
            "size_bytes": size,
            "row_count": 10,
            "col_count": 3,
            "duration_sec": 1,
            "event_key": KEY,
        }
    )


class AuditReadyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "events.jsonl"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write(self, *lines: str) -> None:
        self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_only_complete_non_empty_latest_copies_today_count(self) -> None:
        self.write(
            line("T_READY", "DONE", 500),
            line("T_EMPTY", "DONE", 0),
            line("T_BROKEN", "DONE", 500, "2026-12-03 17:00:00"),
            line("T_BROKEN", "INTERRUPTED", 500, "2026-12-03 18:00:00"),  # a later interruption cancels it
            line("T_REDONE", "INTERRUPTED", 500, "2026-12-03 17:00:00"),
            line("T_REDONE", "DONE", 500, "2026-12-03 18:00:00"),
            line("T_OLD", "DONE", 500, "2026-12-02 18:00:00"),
            "not json",
            json.dumps({"table_name": "x"}),
        )
        self.assertEqual(pulse_collect.read_audit_ready(self.path, DAY), ["T_READY", "T_REDONE"])

    def test_a_missing_file_means_cannot_tell(self) -> None:
        self.assertIsNone(pulse_collect.read_audit_ready(self.path, DAY))

    def test_it_is_off_unless_the_setting_is_on(self) -> None:
        self.write(line("T_READY", "DONE", 500))
        now = datetime(2026, 12, 3, 13, 0)
        env = {"ERIC_AUDIT_LOG": str(self.path)}
        self.assertNotIn("audit_ready", pulse_collect.collect(now, env))
        self.assertNotIn("audit_ready", pulse_collect.collect(now, {**env, "ERIC_READ_AUDIT_STAGES": "0"}))
        self.assertEqual(pulse_collect.collect(now, {**env, "ERIC_READ_AUDIT_STAGES": "1"})["audit_ready"], ["T_READY"])

    def test_a_missing_log_leaves_the_key_out(self) -> None:
        env = {"ERIC_AUDIT_LOG": str(self.path), "ERIC_READ_AUDIT_STAGES": "1"}
        self.assertNotIn("audit_ready", pulse_collect.collect(datetime(2026, 12, 3, 13, 0), env))


class FakeConn:
    def __init__(self, rows: List[Tuple[Any, ...]]) -> None:
        self.rows, self.sql, self.closed = rows, "", False

    def cursor(self) -> "FakeConn":
        return self

    def execute(self, sql: str) -> None:
        self.sql = sql

    def fetchall(self) -> List[Tuple[Any, ...]]:
        return self.rows

    def close(self) -> None:
        self.closed = True


class RegistryAttemptsTest(unittest.TestCase):
    def test_off_without_a_connection_setting(self) -> None:
        self.assertIsNone(pulse_collect.read_registry_attempts({}))
        self.assertNotIn("registry_attempts", pulse_collect.collect(datetime(2026, 12, 3, 13, 0), {}))

    def test_one_read_only_query_gives_counts_by_table(self) -> None:
        conn = FakeConn([("MDN__A", 2), ("bad name", 1), ("MDN__B", 0)])
        got = pulse_collect.read_registry_attempts({"ERIC_READ_CONN": "placeholder"}, lambda text: conn)
        self.assertEqual(got, {"MDN__A": 2, "MDN__B": 0})
        self.assertTrue(conn.sql.startswith("SELECT"))
        self.assertNotIn("UPDATE", conn.sql.upper())
        self.assertTrue(conn.closed)

    def test_a_failure_leaves_the_key_out_and_says_nothing(self) -> None:
        def boom(text: str) -> Any:
            raise RuntimeError("server-abc.example.test refused")

        self.assertIsNone(pulse_collect.read_registry_attempts({"ERIC_READ_CONN": "placeholder"}, boom))

    def test_the_snapshot_carries_the_counts_when_connected(self) -> None:
        env: Dict[str, str] = {"ERIC_READ_CONN": "placeholder"}
        conn = FakeConn([("MDN__A", 1)])
        got = pulse_collect.read_registry_attempts(env, lambda text: conn)
        self.assertEqual(got, {"MDN__A": 1})


if __name__ == "__main__":
    unittest.main()
