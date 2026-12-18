"""The SQL row-count history: the writer touches only its two tables, one transaction per run, and a failure says only its kind.

No database is used here. The connection is a fake that records each statement.
"""

from __future__ import annotations

import dataclasses
import os
import re
import sys
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any, List, Optional, Tuple
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import rowcount_db as db  # noqa: E402
from tools import rowcount_history as hist  # noqa: E402
from tools import run_row_counts as run  # noqa: E402
from watch import rowcounts as rc  # noqa: E402

STARTED = datetime(2026, 12, 18, 12, 0, 0)
ENDED = datetime(2026, 12, 18, 12, 40, 5)


class FakeCursor:
    def __init__(self, log: List[Tuple[Any, ...]], fail_on: Optional[str]) -> None:
        self.log = log
        self.fail_on = fail_on

    def execute(self, sql: str, params: Tuple[Any, ...] = ()) -> None:
        self.log.append(("execute", sql, params))
        if self.fail_on and self.fail_on in sql:
            raise RuntimeError("the text of a driver error can hold a server or login name")

    def executemany(self, sql: str, rows: List[Tuple[Any, ...]]) -> None:
        self.log.append(("executemany", sql, list(rows)))

    def close(self) -> None:
        pass


class FakeConn:
    def __init__(self, fail_on: Optional[str] = None) -> None:
        self.log: List[Tuple[Any, ...]] = []
        self.fail_on = fail_on
        self.committed = 0
        self.rolled_back = 0

    def cursor(self) -> FakeCursor:
        return FakeCursor(self.log, self.fail_on)

    def commit(self) -> None:
        self.committed += 1

    def rollback(self) -> None:
        self.rolled_back += 1

    def close(self) -> None:
        pass


def result(token: str, status: str, reasons: Tuple[str, ...] = ()) -> rc.TableResult:
    return rc.TableResult(token, f"MDN_{token}", status, reasons, 2, 100, 100, 100, 100, 100, "PROD primary key")


RESULTS = [
    result("ACCOUNT", rc.OK),
    result("ALERT", rc.MISMATCH, ("MDN__ALERT__x.txt has no registry row",)),
    result("PATIENT", rc.ERROR, ("could not read 1 file(s): MDN__PATIENT__x.txt (csv.Error)",)),
    result("PAT_ENC", rc.NOT_FINAL, ("not reached before the stop time",)),
]


class HistoryWriterTests(unittest.TestCase):
    def test_only_the_two_monitoring_tables_are_named(self):
        statements = [hist.DELETE_TABLE_ROWS, hist.DELETE_RUN, hist.INSERT_RUN, hist.INSERT_TABLE]
        named = set()
        for sql in statements:
            named |= set(re.findall(r"dbo\.\w+", sql))
        self.assertEqual(named, {hist.RUN_TABLE, hist.TABLE_TABLE})
        for sql in statements:
            self.assertIsNone(
                re.search(
                    r"\b(UPDATE|DROP|ALTER|CREATE|TRUNCATE|EXEC|EXECUTE|GRANT|MERGE|SELECT)\b", sql, re.IGNORECASE
                ),
                sql,
            )

    def test_deletes_only_this_runs_own_rows(self):
        self.assertIn("WHERE run_key = ?", hist.DELETE_TABLE_ROWS)
        self.assertIn("WHERE run_key = ?", hist.DELETE_RUN)

    def test_run_is_written_in_one_transaction_with_its_own_rows_replaced(self):
        conn = FakeConn()
        written = hist.write_run(conn, STARTED, ENDED, "2026-12-18", RESULTS, 7, 90, 1)
        self.assertEqual(written, 4)
        self.assertEqual(conn.committed, 1)
        self.assertEqual(conn.rolled_back, 0)
        kinds = [entry[0] for entry in conn.log]
        self.assertEqual(kinds, ["execute", "execute", "execute", "executemany"])
        self.assertEqual(conn.log[0][1], hist.DELETE_TABLE_ROWS)
        self.assertEqual(conn.log[0][2], ("20261218T120000",))
        self.assertEqual(conn.log[1][1], hist.DELETE_RUN)
        run_params = conn.log[2][2]
        self.assertEqual(run_params[0], "20261218T120000")
        self.assertEqual(run_params[4:9], (4, 1, 1, 1, 1))  # total, ok, mismatch, error, not final
        self.assertEqual(run_params[9:], (7, 90, 1))  # files counted, from cache, exit code
        table_rows = conn.log[3][2]
        self.assertEqual(len(table_rows), 4)
        self.assertEqual(table_rows[1][4], rc.MISMATCH)
        self.assertEqual(table_rows[1][13], "MDN__ALERT__x.txt has no registry row")
        self.assertIsNone(table_rows[0][13])  # an OK table has no reasons

    def test_failure_rolls_back_and_says_only_the_kind(self):
        conn = FakeConn(fail_on=hist.INSERT_RUN.split(" (")[0])
        with self.assertRaises(db.DbError) as cm:
            hist.write_run(conn, STARTED, ENDED, "2026-12-18", RESULTS, 0, 0, 1)
        self.assertEqual(cm.exception.kind, "history write failed")
        self.assertEqual(cm.exception.args, ("history write failed",))
        self.assertEqual(conn.rolled_back, 1)
        self.assertEqual(conn.committed, 0)

    def test_reasons_are_joined_and_capped(self):
        self.assertIsNone(hist.reasons_text(()))
        self.assertEqual(hist.reasons_text(("a", "b")), "a; b")
        self.assertEqual(len(hist.reasons_text(tuple(["x" * 100] * 100))), hist.REASON_CHARS)

    def test_run_key_is_the_start_time(self):
        self.assertEqual(hist.run_key(STARTED), "20261218T120000")

    def test_table_rows_carry_the_counts_and_the_key_source(self):
        rows = hist.table_values("20261218T120000", "2026-12-18", RESULTS[:1])
        self.assertEqual(rows[0][0:3], ("20261218T120000", hist.date(2026, 12, 18), "ACCOUNT"))
        self.assertEqual(rows[0][11], "PROD primary key")
        blank = hist.table_values("k", "2026-12-18", [dataclasses.replace(result("X", rc.OK), key_source="")])
        self.assertIsNone(blank[0][11])


class RunWiringTests(unittest.TestCase):
    def test_no_connection_setting_means_a_line_and_no_write(self):
        cache = rc.CountCache(None)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ERIC_HISTORY_CONN", None)
            with mock.patch.object(run.hist, "write_run") as write:
                line = run.write_history_sql(STARTED, ENDED, "2026-12-18", RESULTS, cache, 1)
        self.assertIn("ERIC_HISTORY_CONN is not set", line)
        write.assert_not_called()

    def test_connection_failure_says_only_the_kind(self):
        cache = rc.CountCache(None)
        with mock.patch.dict(os.environ, {"ERIC_HISTORY_CONN": "not used"}):
            with mock.patch.object(run.db, "connect", side_effect=db.DbError("login failed")):
                line = run.write_history_sql(STARTED, ENDED, "2026-12-18", RESULTS, cache, 1)
        self.assertEqual(line, "history not written: login failed")

    def test_success_line_names_the_run_and_its_row_count(self):
        cache = rc.CountCache(None)
        conn = FakeConn()
        with mock.patch.dict(os.environ, {"ERIC_HISTORY_CONN": "not used"}):
            with mock.patch.object(run.db, "connect", return_value=conn):
                line = run.write_history_sql(STARTED, ENDED, "2026-12-18", RESULTS, cache, 1)
        self.assertEqual(line, "history written: 4 table rows, run 20261218T120000")
        self.assertEqual(conn.committed, 1)

    def test_write_failure_is_reported_and_does_not_raise(self):
        cache = rc.CountCache(None)
        conn = FakeConn(fail_on=hist.INSERT_RUN.split(" (")[0])
        with mock.patch.dict(os.environ, {"ERIC_HISTORY_CONN": "not used"}):
            with mock.patch.object(run.db, "connect", return_value=conn):
                line = run.write_history_sql(STARTED, ENDED, "2026-12-18", RESULTS, cache, 1)
        self.assertEqual(line, "history not written: history write failed")


class SettingsAndCacheTests(unittest.TestCase):
    def test_history_is_off_unless_asked_for_and_must_be_a_bool(self):
        self.assertFalse(rc.parse_config({"enabled": False}).write_history)
        self.assertTrue(rc.parse_config({"enabled": False, "write_history": True}).write_history)
        with self.assertRaises(rc.ConfigError):
            rc.parse_config({"enabled": False, "write_history": "yes"})

    def test_example_settings_keep_history_off(self):
        import json

        example = json.loads((ROOT / "vm" / "row_counts.example.json").read_text(encoding="utf-8-sig"))
        self.assertIs(example["write_history"], False)

    def test_cache_counts_files_read_and_files_from_cache(self):
        cache = rc.CountCache(None)
        cache.put(Path("MDN__X__a.txt"), 10, 1.0, (), rc.Count(5, True))
        self.assertEqual((cache.counted, cache.hits), (1, 0))
        self.assertIsNotNone(cache.get(Path("MDN__X__a.txt"), 10, 1.0, ()))
        self.assertEqual((cache.counted, cache.hits), (1, 1))


if __name__ == "__main__":
    unittest.main()
