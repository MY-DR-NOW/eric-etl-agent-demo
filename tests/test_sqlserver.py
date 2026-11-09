"""SQL Server load target.

Part 1 runs everywhere (no database): the safety gate on schema names, the SQL text, and the pure helpers.
Part 2 runs only when ERIC_SQL_SERVER and ERIC_SQL_DATABASE are set: it signs in once with Entra, works inside a throw-away
`eric_t<random>` schema, and drops it at the end. CI skips it. All data is synthetic.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any, List

from etl import sqlserver
from etl.pipeline import COLUMNS, Config, run_pipeline
from etl.sqlserver import check_schema, dedupe, drop_schema, ensure_schema, merge_sql, schema_statements, to_db
from tests.test_pipeline import HEADER, row

SERVER = os.environ.get("ERIC_SQL_SERVER", "")
DATABASE = os.environ.get("ERIC_SQL_DATABASE", "")
ROOT = Path(__file__).resolve().parent.parent
MARK = "# SYNTHETIC TEST DATA ONLY\n"


class SchemaGateTest(unittest.TestCase):
    def test_only_eric_scratch_schemas_are_allowed(self) -> None:
        for ok in ("eric_demo", "eric_t1a2b3c4", "eric_shadow_2026"):
            self.assertEqual(check_schema(ok), ok)
        for bad in (
            "dbo",
            "sys",
            "PROD",
            "STG",
            "eric",
            "eric_",
            "ERIC_demo",
            "eric_demo;DROP TABLE x",
            "eric demo",
            "eric_a]b",
            "",
        ):
            with self.assertRaises(ValueError, msg=bad):
                check_schema(bad)

    def test_every_entry_point_applies_the_gate(self) -> None:
        for call in (
            lambda: schema_statements("dbo"),
            lambda: merge_sql("dbo"),
            lambda: ensure_schema(object(), "dbo"),
            lambda: drop_schema(object(), "dbo"),
            lambda: sqlserver.run_pipeline_sqlserver(object(), "dbo", Path(".")),
            lambda: sqlserver.process_file(object(), "dbo", 1, Path("x.txt")),
        ):
            with self.assertRaises(ValueError):
                call()


class SqlTextTest(unittest.TestCase):
    def test_every_table_is_created_inside_the_scratch_schema(self) -> None:
        stmts = schema_statements("eric_demo")
        creates = [s for s in stmts if "CREATE TABLE" in s]
        self.assertEqual(len(creates), 6)
        self.assertTrue(all("[eric_demo]." in s for s in creates))
        self.assertFalse(any("[dbo]" in s or "dbo." in s for s in stmts))

    def test_merge_keeps_the_stale_overwrite_guard_and_sends_values_as_parameters(self) -> None:
        sql = merge_sql("eric_demo")
        self.assertIn("src.[As_Of_Date] >= t.[As_Of_Date]", sql)
        self.assertEqual(sql.count("?"), 4)  # file name, run id, two timestamps: never a value pasted into the text
        self.assertIn("[eric_demo].[patient_measure]", sql)

    def test_the_driver_is_not_imported_until_needed(self) -> None:
        code = "import sys, etl.sqlserver; print('pyodbc' in sys.modules)"
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(ROOT), timeout=60)
        self.assertEqual(out.stdout.strip(), "False", out.stderr[-300:])


class HelpersTest(unittest.TestCase):
    def rec(self, pid: str, as_of: str, payer: str = "Synthetic Health Plan A") -> tuple:
        values = row(pid, as_of=as_of, Payer=payer).split("|")
        return tuple(values)

    def test_dedupe_keeps_one_row_per_key_and_the_later_line_wins(self) -> None:
        out = dedupe(
            [self.rec("SYN1", "2026-11-05", "A"), self.rec("SYN1", "2026-11-05", "B"), self.rec("SYN2", "2026-11-05")]
        )
        self.assertEqual(len(out), 2)
        self.assertEqual([r[COLUMNS.index("Payer")] for r in out if r[0] == "SYN1"], ["B"])

    def test_dedupe_never_lets_an_older_row_replace_a_newer_one(self) -> None:
        out = dedupe([self.rec("SYN1", "2026-11-05", "new"), self.rec("SYN1", "2026-11-01", "old")])
        self.assertEqual([r[COLUMNS.index("Payer")] for r in out], ["new"])

    def test_to_db_turns_numbers_into_ints_and_empty_numbers_into_null(self) -> None:
        values = list(self.rec("SYN1", "2026-11-05"))
        values[COLUMNS.index("Age")] = ""
        out = to_db(tuple(values))
        self.assertIsNone(out[COLUMNS.index("Age")])
        self.assertEqual(out[COLUMNS.index("Is_Open")], 1)
        self.assertIsInstance(out[COLUMNS.index("Payer")], str)


@unittest.skipUnless(SERVER and DATABASE, "set ERIC_SQL_SERVER and ERIC_SQL_DATABASE to run against DEV")
class DevDatabaseTest(unittest.TestCase):
    conn: Any
    schema: str

    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = "eric_t" + uuid.uuid4().hex[:8]
        cls.conn = sqlserver.connect_interactive(SERVER, DATABASE)  # one sign-in for the whole class
        ensure_schema(cls.conn, cls.schema)

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            drop_schema(cls.conn, cls.schema)
        finally:
            cls.conn.close()

    def setUp(self) -> None:
        cur = self.conn.cursor()
        for t in reversed(sqlserver.TABLES):
            cur.execute(f"DELETE FROM [{self.schema}].[{t}]")
        self.conn.commit()
        self._tmp = tempfile.TemporaryDirectory()
        self.inbox = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, name: str, lines: List[str], header: str = HEADER) -> Path:
        p = self.inbox / name
        p.write_text(MARK + "\n".join([header] + lines) + "\n", encoding="utf-8")
        return p

    def scalar(self, sql: str, *params: Any) -> Any:
        r = self.conn.cursor().execute(sql, params).fetchone()
        self.conn.commit()
        return r[0]

    def count(self, table: str, where: str = "1=1") -> int:
        return int(self.scalar(f"SELECT COUNT(*) FROM [{self.schema}].[{table}] WHERE {where}"))

    def run_all(self) -> Any:
        return sqlserver.run_pipeline_sqlserver(self.conn, self.schema, self.inbox)

    def test_schema_exists_and_is_isolated(self) -> None:
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM sys.schemas WHERE name = ?", self.schema), 1)
        self.assertEqual(
            self.scalar(
                "SELECT COUNT(*) FROM sys.tables t JOIN sys.schemas s ON s.schema_id = t.schema_id WHERE s.name = ?",
                self.schema,
            ),
            6,
        )

    def test_a_file_loads_and_a_second_run_skips_it(self) -> None:
        self.write("a.txt", [row(f"SYN{i:04d}") for i in range(25)])
        first = self.run_all()
        self.assertEqual(
            (first.status, first.results[0].rows_inserted, first.results[0].rows_updated), ("SUCCESS", 25, 0)
        )
        self.assertEqual(self.count("patient_measure"), 25)
        self.assertEqual(self.count("stg_patient_measure"), 25)  # append-only staging history
        second = self.run_all()
        self.assertEqual(second.results[0].status, "SKIPPED")
        self.assertEqual(self.count("patient_measure"), 25)

    def test_a_newer_file_updates_and_an_older_one_never_overwrites(self) -> None:
        self.write("a.txt", [row("SYN0001", Payer="Synthetic Health Plan A", as_of="2026-11-05")])
        self.run_all()
        (self.inbox / "a.txt").unlink()
        self.write("b.txt", [row("SYN0001", Payer="Synthetic Health Plan B", as_of="2026-11-06")])
        r = self.run_all()
        self.assertEqual((r.results[0].rows_inserted, r.results[0].rows_updated), (0, 1))
        (self.inbox / "b.txt").unlink()
        self.write("c.txt", [row("SYN0001", Payer="Synthetic Health Plan C", as_of="2026-11-01")])
        self.run_all()
        self.assertEqual(self.scalar(f"SELECT Payer FROM [{self.schema}].[patient_measure]"), "Synthetic Health Plan B")

    def test_the_same_patient_twice_in_one_file_loads_one_row(self) -> None:
        self.write(
            "a.txt", [row("SYN0001", Payer="Synthetic Health Plan A"), row("SYN0001", Payer="Synthetic Health Plan B")]
        )
        self.assertEqual(self.run_all().status, "SUCCESS")
        self.assertEqual(self.count("patient_measure"), 1)
        self.assertEqual(self.scalar(f"SELECT Payer FROM [{self.schema}].[patient_measure]"), "Synthetic Health Plan B")

    def test_bad_rows_are_rejected_by_line_and_too_many_fail_the_file(self) -> None:
        good = [row(f"SYN{i:04d}") for i in range(30)]
        self.write("a.txt", good + [row("SYN9999", DOB="01/02/1980")])
        r = self.run_all()
        self.assertEqual((r.status, r.results[0].bad_rows), ("SUCCESS", 1))
        self.assertEqual(self.count("etl_rejected_row"), 1)
        (self.inbox / "a.txt").unlink()
        self.write("b.txt", [row(f"SYN{i:04d}", DOB="nope") for i in range(5)] + [row("SYN8000")])
        r2 = self.run_all()
        self.assertEqual(r2.results[0].status, "FAILED")
        self.assertEqual(self.count("patient_measure"), 30)

    def test_a_changed_header_fails_cleanly_and_loads_nothing(self) -> None:
        self.write("a.txt", [row("SYN0001")], header=HEADER.replace("Measure_Code", "X"))
        r = self.run_all()
        self.assertEqual((r.status, self.count("patient_measure")), ("FAILED", 0))
        self.assertEqual(self.count("etl_file_registry", "status = 'FAILED'"), 1)

    def test_a_database_error_rolls_everything_back_and_a_retry_loads_once(self) -> None:
        self.write("a.txt", [row(f"SYN{i:04d}") for i in range(10)])
        cur = self.conn.cursor()
        cur.execute(
            f"CREATE TRIGGER [{self.schema}].[tr_disk_full] ON [{self.schema}].[patient_measure] AFTER INSERT AS BEGIN THROW 51000, 'disk full', 1; END"
        )
        self.conn.commit()
        try:
            r = self.run_all()
        finally:
            self.conn.cursor().execute(f"DROP TRIGGER [{self.schema}].[tr_disk_full]")
            self.conn.commit()
        self.assertEqual(r.results[0].status, "FAILED")
        self.assertEqual(
            (self.count("patient_measure"), self.count("stg_patient_measure")), (0, 0)
        )  # nothing half-loaded
        self.assertEqual(self.count("etl_file_registry", "status = 'FAILED'"), 1)
        retry = self.run_all()
        self.assertEqual(
            (retry.status, self.count("patient_measure"), self.count("stg_patient_measure")), ("SUCCESS", 10, 10)
        )

    def test_long_text_and_empty_numbers_load(self) -> None:
        self.write("a.txt", [row("SYN0001", First_Name="x" * 5000, Age=""), row("SYN0002")])
        self.assertEqual(self.run_all().status, "SUCCESS")
        self.assertIsNone(
            self.scalar(f"SELECT Age FROM [{self.schema}].[patient_measure] WHERE Patient_ID = 'SYN0001'")
        )

    def test_results_match_the_sqlite_pipeline_for_the_same_files(self) -> None:
        self.write("a.txt", [row(f"SYN{i:04d}", Payer=f"Synthetic Health Plan {i % 3}") for i in range(40)])
        self.write(
            "b.txt", [row(f"SYN{i:04d}", Payer="Synthetic Health Plan Z", as_of="2026-11-06") for i in range(10, 20)]
        )
        self.run_all()
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "x.db"
            run_pipeline(Config(self.inbox, db))
            with closing(sqlite3.connect(str(db))) as c:
                lite = sorted(c.execute("SELECT Patient_ID, Measure_Code, Payer, As_Of_Date, Age FROM patient_measure"))
        cur = self.conn.cursor()
        mssql = sorted(
            tuple(r)
            for r in cur.execute(
                f"SELECT Patient_ID, Measure_Code, Payer, As_Of_Date, Age FROM [{self.schema}].[patient_measure]"
            )
        )
        self.conn.commit()
        self.assertEqual(lite, mssql)


if __name__ == "__main__":
    unittest.main()
