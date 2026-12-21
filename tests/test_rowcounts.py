"""Daily row counts: counting rules, the registry and audit folds, the verdicts, settings and the mail text.

Pure logic: no database, no mail, no real share. Files are built in a temporary folder.
"""

import csv
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from watch import rowcounts as rc  # noqa: E402

KEY = ("ID",)
NOW = datetime(2026, 12, 16, 19, 0, 0)
OLD = NOW - timedelta(days=2)


def ts(day: int, n: int = 0) -> datetime:
    return datetime(2026, 12, day, 6, n, 0)


def load(name, status, src, final, stamp, rid):
    return rc.LoadRow(rid, name, status, src, final, stamp)


class CountLinesTests(unittest.TestCase):
    def test_tab_file_skips_header_and_blank_rows(self):
        lines = ["ID\tNAME\n", "1\ta\n", "\n", "2\tb\n", "\t\t\n"]
        c = rc.count_lines(lines, KEY)
        self.assertEqual(c.rows, 2)
        self.assertTrue(c.header_ok)

    def test_quoted_line_break_is_one_row(self):
        lines = ["ID\tNOTE\n", '1\t"line one\nline two"\n', "2\tplain\n"]
        self.assertEqual(rc.count_lines(lines, KEY).rows, 2)

    def test_nul_bytes_are_stripped_before_reading(self):
        lines = ["ID\tNAME\n", "1\ta\x00\n", "2\tb\n"]
        self.assertEqual(rc.count_lines(lines, KEY).rows, 2)

    def test_pipe_file_is_line_based(self):
        lines = ["ID|NAME\n", "1|a\n", "\n", "2|b\n"]
        c = rc.count_lines(lines, KEY)
        self.assertEqual(c.rows, 2)
        self.assertTrue(c.header_ok)

    def test_first_line_without_key_columns_is_flagged(self):
        c = rc.count_lines(["1\ta\n", "2\tb\n"], KEY)
        self.assertFalse(c.header_ok)
        self.assertEqual(c.rows, 1)  # the ETL skips the first line either way; the flag says why that matters

    def test_empty_file(self):
        self.assertEqual(rc.count_lines([], KEY).rows, 0)


class CacheTests(unittest.TestCase):
    def test_entry_is_reused_only_when_size_mtime_and_key_match(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "f.txt"
            cache = rc.CountCache(Path(d) / "cache.json")
            cache.put(p, 10, 5.0, KEY, rc.Count(7, True))
            self.assertEqual(cache.get(p, 10, 5.0, KEY), rc.Count(7, True))
            self.assertIsNone(cache.get(p, 11, 5.0, KEY))
            self.assertIsNone(cache.get(p, 10, 6.0, KEY))
            self.assertIsNone(cache.get(p, 10, 5.0, ("OTHER",)))

    def test_save_keeps_only_live_paths_and_reloads(self):
        with tempfile.TemporaryDirectory() as d:
            live, gone = Path(d) / "a.txt", Path(d) / "b.txt"
            path = Path(d) / "cache.json"
            cache = rc.CountCache(path)
            cache.put(live, 1, 1.0, KEY, rc.Count(1, True))
            cache.put(gone, 1, 1.0, KEY, rc.Count(2, True))
            cache.save([live])
            again = rc.CountCache(path)
            self.assertEqual(list(again.items), [str(live)])

    def test_damaged_cache_is_ignored_not_trusted(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "cache.json"
            path.write_text("{not json", encoding="utf-8")
            self.assertEqual(rc.CountCache(path).items, {})
            path.write_text(json.dumps(["list"]), encoding="utf-8")
            self.assertEqual(rc.CountCache(path).items, {})


class SftpListTests(unittest.TestCase):
    def _make(self, root: Path, rel: str) -> None:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("ID\tX\n1\tx\n", encoding="utf-8")

    def test_current_and_old_files_are_listed_once_and_other_tables_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self._make(root, "MDN__T1/MDN__T1__a.txt")
            self._make(root, "MDN__T1/Old files/MDN__T1__old.txt")
            self._make(root, "MDN_FULL__T1/MDN_FULL__T1__full.txt")
            self._make(root, "MDN__T1/Old files/MDN__T1__a.txt")  # same name as a current file: listed once, as current
            self._make(root, "MDN__T1/notes.log")
            self._make(root, "MDN__T2/MDN__T2__other.txt")
            names = [(p.name, loc) for p, loc in rc.list_sftp(root, "T1")]
            self.assertEqual(
                names,
                [("MDN_FULL__T1__full.txt", "current"), ("MDN__T1__a.txt", "current"), ("MDN__T1__old.txt", "old")],
            )


class FolderVisibleTests(unittest.TestCase):
    def test_visible_when_either_folder_opens(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertFalse(rc.folder_visible(root, "T1"))
            (root / "MDN_FULL__T1").mkdir()
            self.assertTrue(rc.folder_visible(root, "T1"))


class FoldTests(unittest.TestCase):
    def test_latest_success_wins_and_failed_then_success_is_success(self):
        rows = [
            load("f1.txt", "FAILED", None, None, ts(1), 1),
            load("f1.txt", "SUCCESS", 10, 10, ts(2), 2),
            load("f1.txt", "SUCCESS", 12, 12, ts(3), 3),
        ]
        f = rc.fold(rows)["f1.txt"]
        self.assertEqual((f.status, f.source_rows, f.final_rows), ("SUCCESS", 12, 12))

    def test_only_failed_rows_report_failed(self):
        f = rc.fold([load("f2.txt", "FAILED", None, None, ts(1), 1)])["f2.txt"]
        self.assertEqual(f.status, "FAILED")

    def test_part_rows_fold_into_parent_and_sum_their_success_rows(self):
        rows = [
            load("g_part01.txt", "SUCCESS", 5, 5, ts(1), 1),
            load("g_part02.txt", "SUCCESS", 7, 12, ts(1, 1), 2),
            load("g_part03.txt", "FAILED", None, None, ts(1, 2), 3),
        ]
        f = rc.fold(rows)["g.txt"]
        self.assertEqual((f.status, f.source_rows, f.final_rows), ("SUCCESS", 12, 12))

    def test_in_flight_and_last_final(self):
        rows = [load("h.txt", "PENDING", None, None, ts(1), 1), load("i.txt", "SUCCESS", 3, 40, ts(2), 2)]
        self.assertTrue(rc.in_flight(rows))
        self.assertEqual(rc.last_final(rows), 40)
        self.assertIsNone(rc.last_final([load("j.txt", "FAILED", None, None, ts(1), 1)]))


def _sftp(name, rows, state=rc.COUNTED, header_ok=True, arrived=OLD, location="current"):
    return rc.SftpFile(name, location, rows, header_ok, state, arrived)


def _spec():
    return rc.TableSpec("T", "T", KEY)


def _reg(name, status="SUCCESS", src=3, final=3, rid=1):
    return rc.FileLoad(name, status, src, final)


class JudgeTests(unittest.TestCase):
    def test_everything_matches(self):
        files = [_sftp("MDN__T__a.txt", 3)]
        reg = {"MDN__T__a.txt": _reg("MDN__T__a.txt")}
        aud = {"MDN__T__a.txt": _reg("MDN__T__a.txt")}
        rows = [load("MDN__T__a.txt", "SUCCESS", 3, 3, ts(1), 1)]
        r = rc.judge(_spec(), files, reg, aud, rows, 3)
        self.assertEqual((r.status, r.reasons), (rc.OK, ()))

    def test_row_count_mismatch_between_sftp_and_registry(self):
        files = [_sftp("MDN__T__a.txt", 4)]
        reg = {"MDN__T__a.txt": _reg("MDN__T__a.txt", src=3)}
        aud = {"MDN__T__a.txt": _reg("MDN__T__a.txt", src=3)}
        rows = [load("MDN__T__a.txt", "SUCCESS", 3, 3, ts(1), 1)]
        r = rc.judge(_spec(), files, reg, aud, rows, 3)
        self.assertEqual(r.status, rc.MISMATCH)
        self.assertTrue(any("sftp 4, registry 3, audit 3" in x for x in r.reasons))

    def test_file_never_loaded_and_failed_load(self):
        files = [_sftp("MDN__T__a.txt", 3), _sftp("MDN__T__b.txt", 2)]
        reg = {"MDN__T__b.txt": _reg("MDN__T__b.txt", status="FAILED", src=None, final=None)}
        r = rc.judge(_spec(), files, reg, {}, [], 0)
        self.assertEqual(r.status, rc.MISMATCH)
        self.assertTrue(any("a.txt has no registry row" in x for x in r.reasons))
        self.assertTrue(any("b.txt registry status FAILED" in x for x in r.reasons))

    def test_registry_file_missing_from_sftp_is_a_mismatch(self):
        reg = {"MDN__T__gone.txt": _reg("MDN__T__gone.txt")}
        aud = {"MDN__T__gone.txt": _reg("MDN__T__gone.txt")}
        rows = [load("MDN__T__gone.txt", "SUCCESS", 3, 3, ts(1), 1)]
        r = rc.judge(_spec(), [], reg, aud, rows, 3)
        self.assertEqual(r.status, rc.MISMATCH)
        self.assertTrue(any("not on SFTP: MDN__T__gone.txt" in x for x in r.reasons))

    def test_registry_and_audit_totals_differ(self):
        files = [_sftp("MDN__T__a.txt", 3)]
        reg = {"MDN__T__a.txt": _reg("MDN__T__a.txt", src=3)}
        aud = {"MDN__T__a.txt": _reg("MDN__T__a.txt", src=2)}
        rows = [load("MDN__T__a.txt", "SUCCESS", 3, 3, ts(1), 1)]
        r = rc.judge(_spec(), files, reg, aud, rows, 3)
        self.assertEqual(r.status, rc.MISMATCH)
        self.assertTrue(any("registry vs audit source total" in x for x in r.reasons))

    def test_prod_differs_from_registry_last_final(self):
        files = [_sftp("MDN__T__a.txt", 3)]
        reg = {"MDN__T__a.txt": _reg("MDN__T__a.txt")}
        aud = {"MDN__T__a.txt": _reg("MDN__T__a.txt")}
        rows = [load("MDN__T__a.txt", "SUCCESS", 3, 3, ts(1), 1)]
        r = rc.judge(_spec(), files, reg, aud, rows, 5)
        self.assertEqual(r.status, rc.MISMATCH)
        self.assertTrue(any("PROD 5, registry 3" in x for x in r.reasons))

    def test_no_header_is_flagged(self):
        files = [_sftp("MDN__T__a.txt", 3, header_ok=False)]
        reg = {"MDN__T__a.txt": _reg("MDN__T__a.txt")}
        aud = {"MDN__T__a.txt": _reg("MDN__T__a.txt")}
        rows = [load("MDN__T__a.txt", "SUCCESS", 3, 3, ts(1), 1)]
        r = rc.judge(_spec(), files, reg, aud, rows, 3)
        self.assertEqual(r.status, rc.MISMATCH)
        self.assertTrue(any("no key columns" in x for x in r.reasons))

    def test_a_file_still_being_written_makes_the_table_not_final(self):
        files = [_sftp("MDN__T__a.txt", None, state=rc.WRITING)]
        r = rc.judge(_spec(), files, {}, {}, [], 0)
        self.assertEqual(r.status, rc.NOT_FINAL)

    def test_a_recent_file_not_yet_in_registry_is_not_final_not_a_mismatch(self):
        files = [_sftp("MDN__T__a.txt", 3, state=rc.NEW)]
        r = rc.judge(_spec(), files, {}, {}, [], 0)
        self.assertEqual(r.status, rc.NOT_FINAL)
        self.assertTrue(any("not in the registry yet" in x for x in r.reasons))

    def test_a_load_in_flight_makes_the_table_not_final(self):
        rows = [load("MDN__T__a.txt", "IN_PROGRESS", None, None, ts(1), 1)]
        r = rc.judge(_spec(), [], {}, {}, rows, 0)
        self.assertEqual(r.status, rc.NOT_FINAL)

    def test_unreadable_file_or_database_error_is_an_error(self):
        r = rc.judge(_spec(), [_sftp("MDN__T__a.txt", None, state=rc.UNREADABLE)], {}, {}, [], 0)
        self.assertEqual(r.status, rc.ERROR)
        r2 = rc.judge(_spec(), [], {}, {}, [], None, read_error="could not read the database (query failed)")
        self.assertEqual(r2.status, rc.ERROR)

    def test_no_successful_load_is_a_mismatch(self):
        r = rc.judge(_spec(), [], {}, {}, [load("x", "FAILED", None, None, ts(1), 1)], 0)
        self.assertEqual(r.status, rc.MISMATCH)
        self.assertTrue(any("no successful load" in x for x in r.reasons))

    def test_file_before_min_date_with_no_registry_row_is_skipped_like_the_etl(self):
        # The ETL drops a file dated before MIN_DATE at discovery; it is not counted and not flagged.
        files = [_sftp("MDN__T__2025_10_01.txt", 5), _sftp("MDN__T__2026_12_01.txt", 3)]
        reg = {"MDN__T__2026_12_01.txt": _reg("MDN__T__2026_12_01.txt")}
        aud = {"MDN__T__2026_12_01.txt": _reg("MDN__T__2026_12_01.txt")}
        rows = [load("MDN__T__2026_12_01.txt", "SUCCESS", 3, 3, ts(1), 1)]
        r = rc.judge(_spec(), files, reg, aud, rows, 3, min_date=date(2025, 11, 7))
        self.assertEqual((r.status, r.reasons, r.sftp_files, r.sftp_rows), (rc.OK, (), 1, 3))

    def test_file_before_min_date_is_flagged_when_min_date_is_unknown(self):
        files = [_sftp("MDN__T__2025_10_01.txt", 5)]
        r = rc.judge(_spec(), files, {}, {}, [], 0, min_date=None)
        self.assertEqual(r.status, rc.MISMATCH)
        self.assertTrue(any("2025_10_01.txt has no registry row" in x for x in r.reasons))

    def test_unregistered_file_below_the_watermark_says_the_etl_will_not_load_it(self):
        files = [_sftp("MDN__T__2026_07_23.txt", 2), _sftp("MDN__T__2026_07_31.txt", 3)]
        reg = {"MDN__T__2026_07_31.txt": _reg("MDN__T__2026_07_31.txt")}
        aud = {"MDN__T__2026_07_31.txt": _reg("MDN__T__2026_07_31.txt")}
        rows = [load("MDN__T__2026_07_31.txt", "SUCCESS", 3, 3, ts(1), 1)]
        r = rc.judge(_spec(), files, reg, aud, rows, 3, min_date=date(2025, 11, 7))
        self.assertEqual(r.status, rc.MISMATCH)
        self.assertTrue(any("2026_07_23.txt is dated before" in x and "will not load it now" in x for x in r.reasons))

    def test_failed_file_below_the_watermark_says_the_etl_will_not_retry_it(self):
        files = [_sftp("MDN__T__2026_11_15.txt", 4), _sftp("MDN__T__2026_11_16.txt", 3)]
        reg = {
            "MDN__T__2026_11_15.txt": _reg("MDN__T__2026_11_15.txt", status="FAILED", src=None, final=None),
            "MDN__T__2026_11_16.txt": _reg("MDN__T__2026_11_16.txt"),
        }
        aud = {"MDN__T__2026_11_16.txt": _reg("MDN__T__2026_11_16.txt")}
        rows = [
            load("MDN__T__2026_11_15.txt", "FAILED", None, None, ts(1), 1),
            load("MDN__T__2026_11_16.txt", "SUCCESS", 3, 3, ts(2), 2),
        ]
        r = rc.judge(_spec(), files, reg, aud, rows, 3)
        self.assertTrue(
            any("2026_11_15.txt registry status FAILED" in x and "will not retry it" in x for x in r.reasons)
        )

    def test_audit_success_without_registry_row_is_named_as_that(self):
        files = [_sftp("MDN__T__2026_07_23.txt", 2), _sftp("MDN__T__2026_12_01.txt", 3)]
        reg = {"MDN__T__2026_12_01.txt": _reg("MDN__T__2026_12_01.txt")}
        aud = {
            "MDN__T__2026_07_23.txt": _reg("MDN__T__2026_07_23.txt", src=2),
            "MDN__T__2026_12_01.txt": _reg("MDN__T__2026_12_01.txt"),
        }
        rows = [load("MDN__T__2026_12_01.txt", "SUCCESS", 3, 3, ts(1), 1)]
        r = rc.judge(_spec(), files, reg, aud, rows, 3)
        self.assertTrue(any("audit has a SUCCESS row but the registry has no row for" in x for x in r.reasons))


class FileDateTests(unittest.TestCase):
    def test_date_is_the_first_yyyy_mm_dd_in_the_name_like_the_etl(self):
        self.assertEqual(rc.file_date("MDN__AVAILABILITY__2026_11_15_05_50_46.txt"), date(2026, 11, 15))
        self.assertEqual(rc.file_date("MDN_FULL__T__2026_05_21_15_59_41_part04.txt"), date(2026, 5, 21))

    def test_no_date_or_impossible_date_is_none(self):
        self.assertIsNone(rc.file_date("MDN__T__a.txt"))
        self.assertIsNone(rc.file_date("MDN__T__2026_13_40.txt"))


class ConfigTests(unittest.TestCase):
    def test_example_settings_parse_with_check_off(self):
        cfg = rc.parse_config({"enabled": False, "sftp_root": "SET ON THE VM x"})
        self.assertFalse(cfg.enabled)
        self.assertEqual((cfg.start, cfg.stop), ("12:00", "23:00"))

    def test_enabled_needs_a_real_root_and_recipients(self):
        with self.assertRaises(rc.ConfigError):
            rc.parse_config({"enabled": True, "sftp_root": "SET ON THE VM x", "recipients": ["a@b.org"]})
        with self.assertRaises(rc.ConfigError):
            rc.parse_config({"enabled": True, "sftp_root": "\\\\x\\y", "recipients": []})
        cfg = rc.parse_config({"enabled": True, "sftp_root": "\\\\x\\y", "recipients": ["a@b.org"]})
        self.assertTrue(cfg.enabled)

    def test_times_must_be_hhmm_and_stop_after_start_before_midnight(self):
        with self.assertRaises(rc.ConfigError):
            rc.parse_config({"enabled": False, "sftp_root": "x", "start": "24:00"})
        with self.assertRaises(rc.ConfigError):
            rc.parse_config({"enabled": False, "sftp_root": "x", "start": "18:30", "stop": "18:00"})

    def test_bad_recipient_or_number_is_refused(self):
        with self.assertRaises(rc.ConfigError):
            rc.parse_config({"enabled": False, "sftp_root": "x", "recipients": ["not an address"]})
        with self.assertRaises(rc.ConfigError):
            rc.parse_config({"enabled": False, "sftp_root": "x", "retry_minutes": 1})


class NamesAndTextTests(unittest.TestCase):
    def test_table_list_is_safe_and_complete(self):
        self.assertEqual(rc.valid_tables(), [])
        self.assertEqual(len(rc.TABLES), 140)
        tokens = {s.token for s in rc.TABLES}
        prods = {s.prod_table for s in rc.TABLES}
        for stale in rc.EXCLUDED:
            self.assertNotIn(stale, prods)
            self.assertNotIn(stale, tokens)
        self.assertEqual(len(rc.EXCLUDED), 5)
        self.assertIn("MDN_CLARITY_EMP", prods)
        self.assertIn("F_SCHED_APPT", tokens)

    def test_a_table_without_a_known_key_is_counted_without_the_header_test(self):
        c = rc.count_lines(["ID\tNAME\n", "1\ta\n"], ())
        self.assertEqual(c.rows, 1)
        self.assertTrue(c.header_ok)

    def test_bad_table_name_is_refused(self):
        with self.assertRaises(ValueError):
            rc.like_pattern("T; DROP")
        self.assertIn("bad name", " ".join(rc.valid_tables((rc.TableSpec("A-B", "T", KEY),))))

    def test_like_pattern_escapes_underscores(self):
        self.assertEqual(rc.like_pattern("CLARITY_EMP"), "%\\_\\_CLARITY\\_EMP\\_\\_%")

    def test_mail_says_all_match_or_alerts_and_carries_counts_only(self):
        ok = rc.TableResult("T", "T", rc.OK, (), 2, 6, 6, 6, 6, 6)
        subject, body = rc.render_mail("2026-12-16", [ok])
        self.assertIn("all 1 tables match", subject)
        bad = rc.TableResult("U", "U", rc.MISMATCH, ("row count of f: sftp 4, registry 3, audit 3",), 1, 4, 3, 3, 3, 3)
        subject2, body2 = rc.render_mail("2026-12-16", [ok, bad])
        self.assertIn("ALERT", subject2)
        self.assertIn("1 mismatch or error", subject2)
        self.assertIn("Counts only", body2)
        self.assertIn("row count of f: sftp 4", body2)

    def test_mail_lists_tables_outside_the_check(self):
        ok = rc.TableResult("T", "T", rc.OK, (), 0, 0, 0, 0, 0, 0)
        _, body = rc.render_mail("2026-12-16", [ok], ["CLARITY_DEP_2"])
        self.assertIn("CLARITY_DEP_2", body)

    def test_at_time_builds_the_window(self):
        self.assertEqual(rc.at_time(NOW, "22:30"), datetime(2026, 12, 16, 22, 30, 0))


class CountFileTests(unittest.TestCase):
    def test_reads_a_real_tab_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "MDN__T__x.txt"
            p.write_bytes(b'ID\tNAME\n1\ta\n2\t"b\nc"\n\n3\td\n')
            c = rc.count_file(p, KEY)
            self.assertEqual(c.rows, 3)
            self.assertTrue(c.header_ok)

    def test_field_longer_than_csv_default_is_counted(self):
        # The ETL reads such fields (its csv limit is raised). Reset csv to its default first, so this test fails
        # if the counter does not raise the limit itself.
        csv.field_size_limit(131072)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "MDN__T__x.txt"
            p.write_bytes(b"ID\tNOTE\n1\t" + b"x" * 200_000 + b"\n2\tshort\n")
            c = rc.count_file(p, KEY)
            self.assertEqual(c.rows, 2)
            self.assertTrue(c.header_ok)


class SftpSnapshotTests(unittest.TestCase):
    def test_a_folder_that_cannot_be_opened_is_an_error_not_an_empty_table(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(OSError):
                rc.sftp_snapshot(Path(d), _spec(), rc.CountCache(None), NOW, 10, set(), 120)

    def test_recent_file_is_writing_and_unregistered_recent_is_new(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            folder = root / "MDN__T"
            folder.mkdir()
            a = folder / "MDN__T__a.txt"
            b = folder / "MDN__T__b.txt"
            a.write_text("ID\n1\n", encoding="utf-8")
            b.write_text("ID\n1\n2\n", encoding="utf-8")
            os.utime(a, ((NOW - timedelta(days=2)).timestamp(),) * 2)
            os.utime(b, ((NOW - timedelta(minutes=5)).timestamp(),) * 2)
            now = NOW
            cache = rc.CountCache(None)
            files = rc.sftp_snapshot(root, _spec(), cache, now, 10, {"MDN__T__a.txt"}, 120)
            by = {f.name: f for f in files}
            self.assertEqual(by["MDN__T__a.txt"].state, rc.COUNTED)
            self.assertEqual(by["MDN__T__a.txt"].rows, 1)
            self.assertEqual(by["MDN__T__b.txt"].state, rc.WRITING)  # written five minutes ago, so not yet trusted
            later = now + timedelta(hours=1)
            files2 = rc.sftp_snapshot(root, _spec(), cache, later, 10, {"MDN__T__a.txt"}, 120)
            by2 = {f.name: f for f in files2}
            self.assertEqual(by2["MDN__T__b.txt"].state, rc.NEW)
            self.assertEqual(by2["MDN__T__b.txt"].rows, 2)

    def test_unreadable_file_reason_names_the_error_kind_only(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            folder = root / "MDN__T"
            folder.mkdir()
            a = folder / "MDN__T__a.txt"
            a.write_text("ID\n1\n", encoding="utf-8")
            os.utime(a, ((NOW - timedelta(days=2)).timestamp(),) * 2)
            with mock.patch.object(rc, "count_file", side_effect=PermissionError("denied")):
                files = rc.sftp_snapshot(root, _spec(), rc.CountCache(None), NOW, 10, set(), 120)
            self.assertEqual(files[0].state, rc.UNREADABLE)
            self.assertEqual(files[0].error, "PermissionError")
            r = rc.judge(_spec(), files, {}, {}, [], 0)
            self.assertEqual(r.status, rc.ERROR)
            reason = " ".join(r.reasons)
            self.assertIn("MDN__T__a.txt (PermissionError)", reason)
            self.assertNotIn(d, reason)


class TableListFileTests(unittest.TestCase):
    def test_the_shipped_file_holds_the_140_tables_and_is_valid(self):
        self.assertEqual(rc.valid_tables(), [])
        self.assertEqual(len(rc.TABLES), 140)
        self.assertEqual(len(rc.EXCLUDED), 5)
        self.assertFalse(set(rc.EXCLUDED) & {s.token for s in rc.TABLES})

    def _read(self, text):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "list.json"
            p.write_text(text, encoding="utf-8")
            return rc.read_table_list(p)

    def test_an_entry_is_read_with_its_key_and_excluded_names_are_read(self):
        text = json.dumps(
            {
                "tables": [{"token": "T", "prod_table": "P", "key": ["ID"]}],
                "excluded": [{"name": "X", "last_loaded": "2026-01-01"}],
            }
        )
        specs, excluded, problems = self._read(text)
        self.assertEqual(problems, [])
        self.assertEqual(specs, (rc.TableSpec("T", "P", ("ID",)),))
        self.assertEqual(excluded, ("X",))

    def test_a_missing_file_is_a_problem_not_an_empty_run(self):
        with tempfile.TemporaryDirectory() as d:
            specs, excluded, problems = rc.read_table_list(Path(d) / "missing.json")
        self.assertEqual((specs, excluded), ((), ()))
        self.assertEqual(len(problems), 1)

    def test_a_broken_file_is_a_problem(self):
        specs, _, problems = self._read("{")
        self.assertEqual(specs, ())
        self.assertEqual(len(problems), 1)

    def test_an_entry_without_prod_table_is_a_problem(self):
        specs, _, problems = self._read(json.dumps({"tables": [{"token": "T"}]}))
        self.assertEqual(specs, ())
        self.assertIn("could not be read", problems[0])


class WeeklyAndKeyNotesTests(unittest.TestCase):
    def test_week_lists_missing_days_and_counts_each_day_once(self):
        hist = [
            {"day": "2026-12-14", "table": "A", "result": "MISMATCH"},
            {"day": "2026-12-16", "table": "A", "result": "MISMATCH"},
            {"day": "2026-12-16", "table": "A", "result": "MISMATCH"},  # the same day run twice
            {"day": "2026-12-16", "table": "B", "result": "NOT FINAL"},
        ]
        lines = rc.weekly_notes(hist, "2026-12-18")
        self.assertIn("ran on 2 of 7 days", lines[0])
        self.assertIn("no run on 2026-12-12, 2026-12-13, 2026-12-15, 2026-12-17, 2026-12-18", lines[0])
        self.assertIn("A (2 days)", lines[1])
        self.assertIn("Not final on 2026-12-16: B", " ".join(lines))

    def test_a_clean_week_says_so(self):
        lines = rc.weekly_notes([{"day": "2026-12-18", "table": "A", "result": "OK"}], "2026-12-18")
        self.assertIn("No table failed to match on any day this week.", lines)

    def test_key_notes_say_where_each_key_came_from(self):
        results = [
            rc.TableResult("A", "A", rc.OK, (), 0, 0, 0, 0, None, 0, key_source="PROD primary key"),
            rc.TableResult("B", "B", rc.OK, (), 0, 0, 0, 0, None, 0, key_source="recon key"),
            rc.TableResult("C", "C", rc.OK, (), 0, 0, 0, 0, None, 0, key_source="no key found"),
        ]
        self.assertIn("1 from the PROD primary key, 1 from the recon list, 1 with no key", rc.key_notes(results)[0])

    def test_history_line_holds_counts_and_results_only(self):
        r = rc.TableResult("A", "A", rc.MISMATCH, ("row count of x",), 1, 4, 3, 3, 3, 3, key_source="PROD primary key")
        row = rc.history_row("2026-12-16", r)
        self.assertEqual(row["result"], rc.MISMATCH)
        self.assertEqual(row["sftp_rows"], 4)
        self.assertNotIn("reasons", row)

    def test_notes_go_into_the_mail(self):
        r = rc.TableResult("A", "A", rc.OK, (), 0, 0, 0, 0, None, 0)
        _, body = rc.render_mail("2026-12-18", [r], notes=["Week to 2026-12-18: ran on 7 of 7 days."])
        self.assertIn("Week to 2026-12-18", body)


if __name__ == "__main__":
    unittest.main()
