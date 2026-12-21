"""Daily row counts: the read-only SQL, the connection errors, the per-table read and the day's loop.

No real database: a fake connection answers the three queries by their text. The SFTP side uses files in a temp folder.
"""

import contextlib
import io
import os
import re
import sys
import tempfile
import types
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import rowcount_db as db  # noqa: E402
from tools import run_row_counts as run  # noqa: E402
from watch import rowcounts as rc  # noqa: E402

NOW = datetime(2026, 12, 16, 19, 0, 0)
FORBIDDEN = re.compile(r"\b(INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|CREATE|TRUNCATE|EXEC|EXECUTE|GRANT)\b", re.IGNORECASE)


class SqlTextTests(unittest.TestCase):
    def test_every_statement_is_a_single_select(self):
        for sql in (db.REGISTRY_SQL, db.AUDIT_SQL, db.REGISTRY_TABLES_SQL, db.prod_count_sql("MDN_PATIENT")):
            self.assertTrue(sql.lstrip().upper().startswith("SELECT"), sql)
            self.assertIsNone(FORBIDDEN.search(sql), sql)
            self.assertNotIn(";", sql)

    def test_values_are_parameters_not_text(self):
        self.assertEqual(db.REGISTRY_SQL.count("?"), 1)
        self.assertEqual(db.AUDIT_SQL.count("?"), 1)
        self.assertIn("ESCAPE '\\'", db.REGISTRY_SQL)

    def test_prod_table_name_is_checked_before_it_goes_into_sql(self):
        with self.assertRaises(ValueError):
            db.prod_count_sql("PATIENT; DROP TABLE x")
        self.assertEqual(db.prod_count_sql("MDN_PATIENT"), "SELECT COUNT_BIG(*) FROM dbo.MDN_PATIENT")


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.rows = []

    def execute(self, sql, params=()):
        self.conn.calls.append((sql, tuple(params)))
        if self.conn.fail_on and self.conn.fail_on in sql:
            raise RuntimeError("server Z123 refused the login")  # must never reach the caller's text
        if "ETL_FILE_REGISTRY WHERE" in sql:
            self.rows = self.conn.registry_now()
        elif "ETL_AUDIT_LOG" in sql:
            self.rows = self.conn.audit
        elif "COUNT_BIG" in sql:
            self.rows = [(self.conn.prod,)]
        elif "INFORMATION_SCHEMA" in sql:
            self.rows = [(k,) for k in self.conn.pk]
        else:
            self.rows = [("T",)]

    def fetchall(self):
        return self.rows

    def close(self):
        pass


class FakeConn:
    def __init__(self, registry, audit, prod, moving=False, fail_on=None, pk=("ID",)):
        self.registry = registry
        self.audit = audit
        self.prod = prod
        self.moving = moving
        self.fail_on = fail_on
        self.pk = pk
        self.calls = []
        self.reads = 0

    def registry_now(self):
        self.reads += 1
        if self.moving and self.reads == 2:  # the second registry read sees a different row
            return [(r[0], r[1], "IN_PROGRESS", None, None, r[5]) for r in self.registry]
        return self.registry

    def cursor(self):
        return FakeCursor(self)

    def close(self):
        pass


def reg_row(rid, name, status, src, final, stamp):
    return (rid, name, status, src, final, stamp)


class ReadTests(unittest.TestCase):
    def test_registry_and_audit_rows_map_to_load_rows(self):
        conn = FakeConn(
            [reg_row(1, "MDN__T__a.txt", "SUCCESS", 3, 3, NOW)], [reg_row(9, "MDN__T__a.txt", "SUCCESS", 3, 3, NOW)], 3
        )
        rows = db.registry_rows(conn, "T")
        self.assertEqual((rows[0].file_name, rows[0].status, rows[0].source_rows), ("MDN__T__a.txt", "SUCCESS", 3))
        self.assertEqual(db.prod_rows(conn, "T"), 3)
        self.assertEqual(conn.calls[0][1], ("%\\_\\_T\\_\\_%",))

    def test_query_error_is_reported_by_kind_only(self):
        conn = FakeConn([], [], 0, fail_on="ETL_AUDIT_LOG")
        with self.assertRaises(db.DbError) as cm:
            db.audit_rows(conn, "T")
        self.assertEqual(cm.exception.kind, "query failed")
        self.assertNotIn("Z123", str(cm.exception))

    def test_connect_without_driver_and_login_failure_say_only_a_kind(self):
        with mock.patch.object(db.importlib, "import_module", side_effect=ImportError("pyodbc")):
            with self.assertRaises(db.DbError) as cm:
                db.connect("text")
        self.assertIn("driver missing", cm.exception.kind)

        fake = types.SimpleNamespace(connect=mock.Mock(side_effect=Exception("server Z123 login refused")))
        with mock.patch.object(db.importlib, "import_module", return_value=fake):
            with self.assertRaises(db.DbError) as cm2:
                db.connect("text")
        self.assertEqual(cm2.exception.kind, "login failed")
        self.assertNotIn("Z123", str(cm2.exception))

    def test_snapshot_detects_a_moved_registry(self):
        a = db.registry_rows(FakeConn([reg_row(1, "x", "SUCCESS", 1, 1, NOW)], [], 0), "T")
        b = db.registry_rows(FakeConn([reg_row(1, "x", "IN_PROGRESS", None, None, NOW)], [], 0), "T")
        self.assertNotEqual(db.snapshot(a), db.snapshot(b))


def _write_table(root: Path, spec: rc.TableSpec, rows: int, name: str = "MDN__T__a.txt") -> Path:
    folder = root / f"MDN__{spec.token}"
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    p.write_text("ID\tX\n" + "".join(f"{i}\tv\n" for i in range(rows)), encoding="utf-8")
    old = (NOW - timedelta(days=2)).timestamp()
    os.utime(p, (old, old))
    return p


class CheckTableTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.spec = rc.TableSpec("T", "T", ("ID",))
        self.cfg = rc.parse_config({"enabled": False, "sftp_root": "x"})

    def tearDown(self):
        self.tmp.cleanup()

    def test_matching_table_is_ok(self):
        _write_table(self.root, self.spec, 3)
        stamp = NOW - timedelta(days=2)
        conn = FakeConn(
            [reg_row(1, "MDN__T__a.txt", "SUCCESS", 3, 3, stamp)],
            [reg_row(1, "MDN__T__a.txt", "SUCCESS", 3, 3, stamp)],
            3,
        )
        r = run.check_table(self.spec, conn, self.cfg, self.root, rc.CountCache(None), NOW)
        self.assertEqual(r.status, rc.OK)
        self.assertEqual((r.sftp_rows, r.registry_source, r.prod_rows), (3, 3, 3))

    def test_one_missing_row_is_a_mismatch(self):
        _write_table(self.root, self.spec, 4)
        stamp = NOW - timedelta(days=2)
        conn = FakeConn(
            [reg_row(1, "MDN__T__a.txt", "SUCCESS", 3, 3, stamp)],
            [reg_row(1, "MDN__T__a.txt", "SUCCESS", 3, 3, stamp)],
            3,
        )
        r = run.check_table(self.spec, conn, self.cfg, self.root, rc.CountCache(None), NOW)
        self.assertEqual(r.status, rc.MISMATCH)
        self.assertTrue(any("sftp 4, registry 3" in x for x in r.reasons))

    def test_registry_that_moves_during_the_read_is_not_final(self):
        _write_table(self.root, self.spec, 3)
        stamp = NOW - timedelta(days=2)
        conn = FakeConn([reg_row(1, "MDN__T__a.txt", "SUCCESS", 3, 3, stamp)], [], 3, moving=True)
        r = run.check_table(self.spec, conn, self.cfg, self.root, rc.CountCache(None), NOW)
        self.assertEqual(r.status, rc.NOT_FINAL)

    def test_database_error_makes_only_that_table_an_error(self):
        conn = FakeConn([], [], 0, fail_on="ETL_AUDIT_LOG")
        r = run.check_table(self.spec, conn, self.cfg, self.root, rc.CountCache(None), NOW)
        self.assertEqual(r.status, rc.ERROR)
        self.assertTrue(any("query failed" in x for x in r.reasons))


class DailyLoopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = rc.parse_config({"enabled": True, "sftp_root": str(self.root), "recipients": ["a@b.org"]})

    def tearDown(self):
        self.tmp.cleanup()

    def test_not_final_tables_are_checked_again_until_stop_then_the_loop_ends(self):
        clock = {"now": NOW.replace(hour=18, minute=30)}
        slept = []

        def now_fn():
            return clock["now"]

        def sleep(sec):
            slept.append(sec)
            clock["now"] = clock["now"] + timedelta(seconds=sec)

        calls = []

        def fake_check(spec, conn, cfg, root, cache, now):
            calls.append(now)
            return rc.judge(spec, [], {}, {}, [rc.LoadRow(1, spec.token, "PENDING", None, None, now)], 0)

        with mock.patch.object(run, "check_table", side_effect=fake_check):
            results = run.run_daily(self.cfg, object(), self.root, rc.CountCache(None), now_fn, sleep)
        self.assertEqual(len(results), len(rc.TABLES))
        self.assertTrue(all(r.status == rc.NOT_FINAL for r in results.values()))
        self.assertLessEqual(clock["now"], NOW.replace(hour=23, minute=0) + timedelta(minutes=1))
        self.assertGreater(len(calls), len(rc.TABLES))  # a second and later pass happened

    def test_a_run_cut_short_by_the_stop_time_says_which_tables_were_not_reached(self):
        clock = {"now": NOW.replace(hour=18, minute=30)}

        def now_fn():
            return clock["now"]

        def sleep(sec):
            clock["now"] = clock["now"] + timedelta(seconds=sec)

        def fake_check(spec, conn, cfg, root, cache, now):
            clock["now"] = clock["now"] + timedelta(minutes=2)
            return rc.judge(spec, [], {}, {}, [], 0)

        with mock.patch.object(run, "check_table", side_effect=fake_check):
            results = run.run_daily(self.cfg, object(), self.root, rc.CountCache(None), now_fn, sleep, stop_at="18:40")
        reached = [r for r in results.values() if "not reached" not in " ".join(r.reasons)]
        self.assertGreater(len(reached), 0)
        self.assertLess(len(reached), len(rc.TABLES))
        self.assertTrue(any("not reached before the stop time" in " ".join(r.reasons) for r in results.values()))

    def test_switched_off_does_nothing(self):
        with mock.patch.object(run.db, "connect") as conn:
            with mock.patch.object(run, "CACHE_FILE", self.root / "c.json"):
                code = run.main(["--config", str(self.root / "missing.json")])
        self.assertEqual(code, 0)
        conn.assert_not_called()

    def test_check_connection_refuses_placeholder_root(self):
        cfg_path = self.root / "row_counts.json"
        cfg_path.write_text('{"enabled": false, "sftp_root": "SET ON THE VM x"}', encoding="utf-8")
        with mock.patch.dict(os.environ, {"ERIC_READ_CONN": ""}):
            code = run.main(["--config", str(cfg_path), "--check-connection"])
        self.assertEqual(code, 2)


class PrimaryKeyTests(unittest.TestCase):
    def test_primary_key_query_is_select_only_and_takes_one_parameter(self):
        self.assertTrue(db.PRIMARY_KEY_SQL.lstrip().upper().startswith("SELECT"))
        self.assertIsNone(FORBIDDEN.search(db.PRIMARY_KEY_SQL))
        self.assertEqual(db.PRIMARY_KEY_SQL.count("?"), 1)

    def test_primary_key_columns_come_back_in_order(self):
        self.assertEqual(db.primary_key(FakeConn([], [], 0, pk=("TAR_ID", "LINE")), "MDN_X"), ("TAR_ID", "LINE"))
        self.assertEqual(db.primary_key(FakeConn([], [], 0, pk=()), "MDN_X"), ())

    def test_bad_table_name_is_refused_before_the_query(self):
        with self.assertRaises(ValueError):
            db.primary_key(FakeConn([], [], 0), "X; DROP")

    def test_the_primary_key_sets_the_header_test_over_the_recon_list(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _write_table(root, rc.TableSpec("T", "T", ("ID",)), 3)  # the header is "ID" and "X"
            stamp = NOW - timedelta(days=2)
            conn = FakeConn(
                [reg_row(1, "MDN__T__a.txt", "SUCCESS", 3, 3, stamp)],
                [reg_row(1, "MDN__T__a.txt", "SUCCESS", 3, 3, stamp)],
                3,
                pk=("ID",),
            )
            cfg = rc.parse_config({"enabled": False, "sftp_root": "x"})
            r = run.check_table(rc.TableSpec("T", "T", ("OLD",)), conn, cfg, root, rc.CountCache(None), NOW)
            self.assertEqual(r.key_source, "PROD primary key")
            self.assertEqual(r.status, rc.OK)

    def test_a_table_with_no_key_anywhere_is_counted_and_says_so(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            _write_table(root, rc.TableSpec("T", "T", ()), 2)
            stamp = NOW - timedelta(days=2)
            conn = FakeConn(
                [reg_row(1, "MDN__T__a.txt", "SUCCESS", 2, 2, stamp)],
                [reg_row(1, "MDN__T__a.txt", "SUCCESS", 2, 2, stamp)],
                2,
                pk=(),
            )
            cfg = rc.parse_config({"enabled": False, "sftp_root": "x"})
            r = run.check_table(rc.TableSpec("T", "T", ()), conn, cfg, root, rc.CountCache(None), NOW)
            self.assertEqual(r.key_source, "no key found")
            self.assertEqual(r.status, rc.OK)


class SafetyTests(unittest.TestCase):
    """The count never deletes, renames or moves a file, and it never writes to the share."""

    MODULES = ("watch/rowcounts.py", "tools/rowcount_db.py", "tools/run_row_counts.py")

    def test_no_delete_rename_or_move_in_the_count_modules(self):
        for rel in self.MODULES:
            text = (ROOT / rel).read_text(encoding="utf-8")
            for bad in (
                "os.remove(",
                "os.unlink(",
                ".unlink(",
                "rmtree(",
                "os.rename(",
                ".rename(",
                "shutil",
                "removedirs(",
            ):
                self.assertNotIn(bad, text, f"{bad} found in {rel}")

    def test_the_only_replace_is_the_cache_file_in_the_sandbox(self):
        text = (ROOT / "watch/rowcounts.py").read_text(encoding="utf-8")
        self.assertEqual(text.count("os.replace("), 1)
        self.assertIn("self.path.with_suffix", text)

    def test_the_share_is_only_opened_for_reading(self):
        text = (ROOT / "watch/rowcounts.py").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r'open\([^)]*"[wa]', text))


class MissingShareFolderTests(unittest.TestCase):
    def test_run_stops_with_exit_2_and_says_why_when_the_folder_cannot_be_opened(self):
        with tempfile.TemporaryDirectory() as d:
            cfg_path = Path(d) / "row_counts.json"
            cfg_path.write_text(
                '{"enabled": true, "sftp_root": "%s", "recipients": ["amaan.kalemullah@mydrnow.com"],'
                ' "start": "12:00", "stop": "23:00", "retry_minutes": 20, "grace_minutes": 120,'
                ' "writing_minutes": 10}' % (Path(d) / "missing").as_posix(),
                encoding="utf-8",
            )
            with mock.patch.object(run, "send", return_value="mock") as send, mock.patch.dict(
                os.environ, {"ERIC_READ_CONN": "placeholder"}
            ), mock.patch.object(run.db, "connect") as connect:
                code = run.main(["--config", str(cfg_path)])
            self.assertEqual(code, 2)
            connect.assert_not_called()
            body = send.call_args.args[2]
            self.assertIn("could not be opened from this task", body)
            self.assertIn("(not found:", body)
            self.assertNotIn(d, body)  # the reason never carries a path


class FolderProblemTests(unittest.TestCase):
    """The reason a folder cannot be opened: a kind or an error number, never the path or the system message."""

    def _config(self, folder: str) -> str:
        return (
            '{"enabled": true, "sftp_root": "%s", "recipients": ["amaan.kalemullah@mydrnow.com"],'
            ' "start": "12:00", "stop": "23:00", "retry_minutes": 20, "grace_minutes": 120,'
            ' "writing_minutes": 10}' % folder
        )

    def test_a_readable_folder_has_no_problem(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(run.folder_problem(Path(d)))

    def test_a_missing_folder_is_not_found_and_the_hint_names_drive_letters_and_source_dir(self):
        with tempfile.TemporaryDirectory() as d:
            why = run.folder_problem(Path(d) / "missing")
        self.assertIsNotNone(why)
        assert why is not None
        self.assertTrue(why.startswith("not found:"))
        self.assertIn("drive letter", why)
        self.assertIn("SOURCE_DIR", why)

    def test_a_file_is_not_a_folder(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.txt"
            f.write_text("x", encoding="utf-8")
            self.assertEqual(run.folder_problem(f), "sftp_root is not a folder")

    def test_permission_denied_names_the_account_and_holds_no_path(self):
        err = PermissionError(13, "Access is denied", "SECRET_FOLDER")
        with mock.patch.object(run.os, "scandir", side_effect=err):
            why = run.folder_problem(Path("x"))
        self.assertEqual(why, "access denied for the account running the task")

    def test_any_other_error_gives_only_its_number(self):
        with mock.patch.object(run.os, "scandir", side_effect=OSError(5, "boom", "SECRET_FOLDER")):
            self.assertEqual(run.folder_problem(Path("x")), "error 5")

    def test_the_mail_says_access_denied_when_the_account_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            cfg_path = Path(d) / "row_counts.json"
            cfg_path.write_text(self._config(Path(d).as_posix()), encoding="utf-8")
            with mock.patch.object(run, "send", return_value="mock") as send, mock.patch.dict(
                os.environ, {"ERIC_READ_CONN": "placeholder"}
            ), mock.patch.object(run.db, "connect") as connect, mock.patch.object(
                run, "folder_problem", return_value="access denied for the account running the task"
            ):
                code = run.main(["--config", str(cfg_path)])
        self.assertEqual(code, 2)
        connect.assert_not_called()
        self.assertIn("(access denied for the account running the task)", send.call_args.args[2])

    def test_check_connection_shows_the_reason(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = rc.parse_config({"enabled": False, "sftp_root": str(Path(d) / "missing")})
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = run.check_connection(cfg, "")
        self.assertEqual(code, 2)
        self.assertIn("FAIL SFTP folder readable: not found:", out.getvalue())
        self.assertNotIn(d, out.getvalue())


class LauncherAndInstallerTests(unittest.TestCase):
    def test_launcher_holds_no_server_names_or_shares(self):
        text = (ROOT / "tools" / "run_row_counts.bat").read_text(encoding="utf-8")
        self.assertNotIn("\\\\", text)
        self.assertIsNone(re.search(r"\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}", text))
        self.assertIn('if "%ERIC_EXIT%"=="1" set ERIC_EXIT=0', text)

    def test_example_config_holds_no_real_path_or_address(self):
        text = (ROOT / "vm" / "row_counts.example.json").read_text(encoding="utf-8")
        self.assertNotIn("\\\\", text)
        self.assertIn('"enabled": false', text)

    def test_installer_registers_the_evening_task_and_expected_tasks_list_it(self):
        ps = (ROOT / "vm" / "install_eric_vm.ps1").read_text(encoding="utf-8")
        self.assertIn("'ERIC VM Row Counts'", ps)
        self.assertIn("'12:00pm'", ps)
        self.assertIn("-ExecutionTimeLimit (New-TimeSpan -Hours 11 -Minutes 30)", ps)
        self.assertIn("-RestartCount 3", ps)
        import json

        names = [
            t["name"] for t in json.loads((ROOT / "vm" / "expected_tasks.json").read_text(encoding="utf-8"))["tasks"]
        ]
        self.assertIn("ERIC VM Row Counts", names)


if __name__ == "__main__":
    unittest.main()


class _OneQueryCursor:
    def __init__(self, rows):
        self._rows = rows

    def execute(self, sql, params=()):
        self.sql = sql

    def fetchall(self):
        return self._rows

    def close(self):
        pass


class _OneQueryConn:
    def __init__(self, rows):
        self._rows = rows

    def cursor(self):
        return _OneQueryCursor(self._rows)


class MinDateTests(unittest.TestCase):
    def test_min_date_parses_the_etl_config_value(self):
        self.assertEqual(db.min_date(_OneQueryConn([("2025-11-07",)])), date(2025, 11, 7))

    def test_missing_or_bad_value_means_nothing_is_skipped(self):
        self.assertIsNone(db.min_date(_OneQueryConn([])))
        self.assertIsNone(db.min_date(_OneQueryConn([("soon",)])))

    def test_min_date_query_is_select_only_on_etl_config(self):
        self.assertTrue(db.MIN_DATE_SQL.lstrip().upper().startswith("SELECT"))
        self.assertIsNone(FORBIDDEN.search(db.MIN_DATE_SQL))
        self.assertIn("dbo.ETL_CONFIG", db.MIN_DATE_SQL)
