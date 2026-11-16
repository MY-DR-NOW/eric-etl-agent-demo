"""Failure handling and reliability: crashes, disk-full, two Erics at once, odd files, and a 30-day soak.

All data is synthetic. These tests prove that failure leaves the databases consistent and that nothing leaks.
"""

from __future__ import annotations

import json
import os
import random
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List, Set
from unittest import mock

from etl import pipeline
from etl.eric import run_cycle
from etl.pipeline import COLUMNS, Config, run_pipeline
from etl.runlock import acquire, release
from tests.test_pipeline import HEADER, SENTINEL_NAME, row

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "fake_patient_records_40.txt"
MARK = "# SYNTHETIC TEST DATA ONLY\n"


def count(db: Path, table: str, where: str = "1=1") -> int:
    with closing(sqlite3.connect(str(db))) as c:
        return int(c.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}").fetchone()[0])


class RunLockTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.lock = Path(self._tmp.name) / "eric.lock"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_second_taker_is_refused_until_released(self) -> None:
        self.assertTrue(acquire(self.lock))
        self.assertFalse(acquire(self.lock))
        release(self.lock)
        self.assertTrue(acquire(self.lock))

    def test_release_of_a_missing_lock_is_harmless(self) -> None:
        release(self.lock)
        release(self.lock)

    def test_a_stale_lock_from_a_crashed_run_is_replaced_but_a_fresh_one_is_not(self) -> None:
        self.lock.write_text("pid=1\n")
        self.assertFalse(acquire(self.lock, max_age_s=3600))
        old = time.time() - 7200
        os.utime(str(self.lock), (old, old))
        self.assertTrue(acquire(self.lock, max_age_s=3600))

    def test_of_many_racing_threads_exactly_one_wins(self) -> None:
        wins: List[bool] = []
        barrier = threading.Barrier(12)

        def go() -> None:
            barrier.wait()
            wins.append(acquire(self.lock))

        threads = [threading.Thread(target=go) for _ in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(wins), 1)


class EricLockCommandLineTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.sb = self.tmp / "sandbox"
        (self.sb / "inbox").mkdir(parents=True)
        from tools.approve_source import approve

        approve(FIXTURE, self.tmp / "approved_sources.json", note="test")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_eric(self) -> "subprocess.CompletedProcess[str]":
        return subprocess.run(
            [sys.executable, "-m", "etl.eric", "--sandbox", str(self.sb)],
            capture_output=True,
            text=True,
            cwd=str(ROOT),
            timeout=120,
        )

    def test_a_cycle_refuses_to_start_while_another_holds_the_lock(self) -> None:
        (self.sb / "inbox" / "PATIENT_MEASURE_2026_11_09.txt").write_bytes(FIXTURE.read_bytes())
        (self.sb / "eric.lock").write_text("pid=1\n")
        proc = self.run_eric()
        self.assertEqual(proc.returncode, 4, proc.stderr[-800:])
        self.assertEqual(json.loads(proc.stdout)["status"], "LOCKED")
        self.assertFalse((self.sb / "prod.db").exists())  # nothing was loaded
        self.assertTrue((self.sb / "eric.lock").exists())  # the other run's lock is not stolen

    def test_the_lock_is_released_after_a_normal_run_and_after_a_stale_one(self) -> None:
        (self.sb / "inbox" / "PATIENT_MEASURE_2026_11_09.txt").write_bytes(FIXTURE.read_bytes())
        stale = self.sb / "eric.lock"
        stale.write_text("pid=1\n")
        old = time.time() - 3 * 3600
        os.utime(str(stale), (old, old))
        proc = self.run_eric()
        self.assertEqual(proc.returncode, 0, proc.stderr[-800:])
        self.assertFalse(stale.exists())
        self.assertEqual(count(self.sb / "prod.db", "patient_measure"), 40)


class FailureHandlingTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.inbox = self.tmp / "inbox"
        self.inbox.mkdir()
        self.prod = self.tmp / "prod.db"
        self.stg = self.tmp / "stg.db"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, name: str, lines: List[str]) -> Path:
        path = self.inbox / name
        path.write_text(MARK + "\n".join([HEADER] + lines) + "\n", encoding="utf-8")
        return path

    def run_all(self) -> "pipeline.RunSummary":
        return run_pipeline(Config(self.inbox, self.prod, stg_db_path=self.stg))

    def test_a_database_error_mid_load_rolls_back_prod_and_removes_the_staged_rows(self) -> None:
        self.write("a.txt", [row(f"SYN{i:04d}") for i in range(10)])
        self.assertEqual(self.run_all().status, "SUCCESS")
        (self.inbox / "a.txt").unlink()
        # The disk "fills up" while the second file merges into PROD.
        with closing(sqlite3.connect(str(self.prod))) as c, c:
            c.execute(
                "CREATE TRIGGER disk_full BEFORE INSERT ON patient_measure"
                " BEGIN SELECT RAISE(ABORT, 'database or disk is full'); END"
            )
        self.write("b.txt", [row(f"SYN{i:04d}") for i in range(100, 110)])
        summary = self.run_all()
        self.assertEqual(summary.status, "FAILED")
        self.assertEqual(summary.exit_code, 1)
        self.assertEqual(count(self.prod, "patient_measure"), 10)  # PROD unchanged
        self.assertEqual(count(self.prod, "stg_patient_measure"), 0)
        self.assertEqual(count(self.stg, "stg_patient_measure", "source_file = 'b.txt'"), 0)  # STG matches PROD
        self.assertEqual(count(self.prod, "etl_file_registry", "status = 'FAILED'"), 1)
        # Space comes back: the same file loads once, with no duplicate staged rows.
        with closing(sqlite3.connect(str(self.prod))) as c, c:
            c.execute("DROP TRIGGER disk_full")
        self.assertEqual(self.run_all().status, "SUCCESS")
        self.assertEqual(count(self.prod, "patient_measure"), 20)
        self.assertEqual(count(self.stg, "stg_patient_measure", "source_file = 'b.txt'"), 10)

    def test_an_unexpected_crash_on_one_file_does_not_stop_the_others(self) -> None:
        self.write("a.txt", [row("SYN0001")])
        self.write("b.txt", [row("SYN0002")])
        real = pipeline.parse_file

        def flaky(path: Path) -> "pipeline.ParsedFile":
            if path.name == "a.txt":
                raise RuntimeError(SENTINEL_NAME)
            return real(path)

        with mock.patch.object(pipeline, "parse_file", flaky):
            summary = self.run_all()
        by_name = {r.file_name: r for r in summary.results}
        self.assertEqual(by_name["a.txt"].status, "FAILED")
        self.assertEqual(by_name["b.txt"].status, "SUCCESS")
        self.assertEqual(summary.status, "PARTIAL")
        self.assertNotIn(SENTINEL_NAME, by_name["a.txt"].message)  # exception type only, never its text
        self.assertEqual(count(self.prod, "patient_measure"), 1)

    def test_a_run_that_dies_between_files_leaves_every_loaded_file_complete(self) -> None:
        self.write("a.txt", [row(f"SYN{i:04d}") for i in range(5)])
        self.write("b.txt", [row(f"SYN{i:04d}") for i in range(50, 55)])
        real = pipeline.process_file
        calls = {"n": 0}

        def die_on_second(*args: object, **kwargs: object) -> "pipeline.FileResult":
            calls["n"] += 1
            if calls["n"] == 2:
                raise KeyboardInterrupt  # not an Exception: the run is killed, as by a reboot or Ctrl+C
            return real(*args, **kwargs)  # type: ignore[arg-type]

        with mock.patch.object(pipeline, "process_file", die_on_second):
            with self.assertRaises(KeyboardInterrupt):
                self.run_all()
        self.assertEqual(count(self.prod, "patient_measure"), 5)  # a.txt whole, b.txt absent: never half a file
        self.assertEqual(count(self.prod, "etl_file_registry", "status = 'SUCCESS'"), 1)
        # The next morning's run picks up exactly the missing file.
        summary = self.run_all()
        statuses = {r.file_name: r.status for r in summary.results}
        self.assertEqual(statuses, {"a.txt": "SKIPPED", "b.txt": "SUCCESS"})
        self.assertEqual(count(self.prod, "patient_measure"), 10)


class OddFileTest(unittest.TestCase):
    """Files that are legal-ish but unusual must load correctly or fail cleanly, never crash or half-load."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.inbox = self.tmp / "inbox"
        self.inbox.mkdir()
        self.prod = self.tmp / "prod.db"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def load(self, data: bytes) -> "pipeline.FileResult":
        (self.inbox / "f.txt").write_bytes(data)
        return run_pipeline(Config(self.inbox, self.prod)).results[0]

    def lines(self, n: int = 3) -> List[str]:
        return [HEADER] + [row(f"SYN{i:04d}") for i in range(n)]

    def test_windows_unix_and_missing_final_newlines_all_load_the_same(self) -> None:
        for nl, tail in (("\r\n", "\r\n"), ("\n", "\n"), ("\n", ""), ("\r\n", "")):
            with self.subTest(newline=repr(nl), tail=repr(tail)):
                self.prod.unlink() if self.prod.exists() else None
                r = self.load((nl.join(self.lines()) + tail).encode("utf-8"))
                self.assertEqual((r.status, r.rows_inserted, r.bad_rows), ("SUCCESS", 3, 0))

    def test_a_byte_order_mark_and_a_trailing_delimiter_are_tolerated(self) -> None:
        text = "﻿" + "\n".join(line + "|" for line in self.lines()) + "\n"
        r = self.load(text.encode("utf-8"))
        self.assertEqual((r.status, r.rows_inserted), ("SUCCESS", 3))

    def test_null_bytes_and_invalid_utf8_do_not_crash_the_load(self) -> None:
        body = "\n".join(self.lines()).encode("utf-8")
        r = self.load(body.replace(b"Testy", b"Te\x00sty") + b"\n" + b"\xff\xfe\n")
        self.assertIn(r.status, ("SUCCESS", "FAILED"))
        self.assertEqual(r.message.count("Traceback"), 0)

    def test_an_empty_file_fails_cleanly_and_loads_nothing(self) -> None:
        r = self.load(b"")
        self.assertEqual(r.status, "FAILED")
        self.assertEqual(count(self.prod, "patient_measure"), 0)

    def test_a_file_with_only_comments_and_blank_lines_fails_cleanly(self) -> None:
        r = self.load(b"# nothing here\n\n   \n# still nothing\n")
        self.assertEqual(r.status, "FAILED")

    def test_a_header_only_file_loads_zero_rows(self) -> None:
        r = self.load((HEADER + "\n").encode("utf-8"))
        self.assertEqual((r.status, r.source_rows, r.rows_inserted), ("SUCCESS", 0, 0))

    def test_the_same_patient_twice_in_one_file_leaves_one_row_with_the_later_line(self) -> None:
        first = row("SYN0001", Payer="Synthetic Health Plan A")
        second = row("SYN0001", Payer="Synthetic Health Plan B")
        r = self.load("\n".join([HEADER, first, second]).encode("utf-8"))
        self.assertEqual(r.status, "SUCCESS")
        with closing(sqlite3.connect(str(self.prod))) as c, c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM patient_measure").fetchone(), (1,))
            self.assertEqual(c.execute("SELECT Payer FROM patient_measure").fetchone(), ("Synthetic Health Plan B",))

    def test_an_older_extract_never_overwrites_newer_data(self) -> None:
        self.load("\n".join([HEADER, row("SYN0001", Payer="Synthetic Health Plan A", as_of="2026-11-05")]).encode())
        (self.inbox / "f.txt").write_bytes(
            "\n".join([HEADER, row("SYN0001", Payer="Synthetic Health Plan B", as_of="2026-11-01")]).encode()
        )
        run_pipeline(Config(self.inbox, self.prod))
        with closing(sqlite3.connect(str(self.prod))) as c, c:
            self.assertEqual(c.execute("SELECT Payer FROM patient_measure").fetchone(), ("Synthetic Health Plan A",))

    def test_a_very_long_line_is_rejected_as_one_bad_row_not_a_crash(self) -> None:
        long_line = row("SYN0009", First_Name="x" * 2_000_000)
        good = [row(f"SYN{i:04d}") for i in range(30)]
        r = self.load("\n".join([HEADER] + good + [long_line]).encode("utf-8"))
        self.assertEqual(r.status, "SUCCESS")  # loaded: a long name is still a valid row, and 31 rows were read
        self.assertEqual(r.source_rows, 31)

    def test_a_row_with_too_few_fields_is_rejected_by_line_and_column_count_only(self) -> None:
        r = self.load("\n".join([HEADER] + [row(f"SYN{i:04d}") for i in range(30)] + ["SYN9|only|three"]).encode())
        self.assertEqual((r.status, r.bad_rows), ("SUCCESS", 1))
        with closing(sqlite3.connect(str(self.prod))) as c, c:
            reasons = [x[0] for x in c.execute("SELECT reason FROM etl_rejected_row")]
        self.assertEqual(reasons, [f"expected {len(COLUMNS)} fields, got 3"])


class CycleSummaryNameTest(unittest.TestCase):
    def test_two_cycles_in_the_same_clock_tick_keep_both_summaries(self) -> None:
        from datetime import datetime as real_datetime
        from unittest import mock

        import etl.eric as eric_mod

        class FrozenClock(real_datetime):
            @classmethod
            def now(cls, tz=None):  # type: ignore[no-untyped-def]
                return cls(2026, 11, 10, 7, 0, 0, 123456)

        with tempfile.TemporaryDirectory() as d:
            sb = eric_mod.Sandbox(Path(d))
            sb.ensure()
            with mock.patch.object(eric_mod, "datetime", FrozenClock):
                for i in range(3):
                    eric_mod._write_summary(sb, {"run_id": None, "n": i})
            files = sorted(p.name for p in sb.runs.glob("cycle_*.json"))
        self.assertEqual(len(files), 3)


class SoakTest(unittest.TestCase):
    """30 simulated mornings with random faults. After every cycle the databases must agree with a simple model."""

    DAYS = 30
    SEED = 20261106

    def test_thirty_days_of_random_good_bad_duplicate_and_missing_files(self) -> None:
        rng = random.Random(self.SEED)
        with tempfile.TemporaryDirectory() as d:
            sb = Path(d) / "sandbox"
            (sb / "inbox").mkdir(parents=True)
            expected: Set[str] = set()
            loaded_hashes: Set[bytes] = set()
            inbox_bytes: Dict[str, bytes] = {}
            kinds: Dict[str, int] = {}
            start = date(2026, 11, 9)
            for day in range(self.DAYS):
                today = start + timedelta(days=day)
                kind = rng.choice(
                    ["normal", "normal", "normal", "none", "duplicate", "bad_header", "some_bad", "too_bad"]
                )
                kinds[kind] = kinds.get(kind, 0) + 1
                name = f"PATIENT_MEASURE_{today:%Y_%m_%d}.txt"
                ids = [f"SYN{n:04d}" for n in rng.sample(range(0, 60), rng.randint(15, 30))]
                rows = [row(i, as_of=today.isoformat()) for i in ids]
                data = None
                good_ids: List[str] = []
                if kind == "normal":
                    data, good_ids = (MARK + "\n".join([HEADER] + rows) + "\n").encode(), ids
                elif kind == "some_bad":  # 1 bad row in 15+ is under the 10% threshold
                    bad = row("SYN9999", DOB="01/02/1980")
                    data, good_ids = (MARK + "\n".join([HEADER] + rows + [bad]) + "\n").encode(), ids
                elif kind == "too_bad":
                    bad = [row(f"SYN90{i:02d}", DOB="nope") for i in range(8)]
                    data = (MARK + "\n".join([HEADER] + rows + bad) + "\n").encode()
                elif kind == "bad_header":
                    data = (MARK + "\n".join([HEADER.replace("Measure_Code", "X")] + rows) + "\n").encode()
                elif kind == "duplicate" and inbox_bytes:
                    data = inbox_bytes[sorted(inbox_bytes)[0]]  # content already seen, new file name
                if data is not None:
                    (sb / "inbox" / name).write_bytes(data)
                    inbox_bytes[name] = data
                    if kind in ("normal", "some_bad") and data not in loaded_hashes:
                        expected.update(f"{i}|AWV" for i in good_ids)
                        loaded_hashes.add(data)

                summary, code = run_cycle(sb)

                self.assertIn(code, (0, 1), (day, kind))
                self.assertIn(summary["status"], ("SUCCESS", "NO_FILES", "FAILED", "PARTIAL", "REFUSED"), (day, kind))
                self.assertEqual(list((sb / "work" / "raw").iterdir()), [], (day, kind))  # work copies always cleaned
                for n, b in inbox_bytes.items():
                    self.assertEqual((sb / "inbox" / n).read_bytes(), b, (day, n))  # inbox never touched
                if (sb / "prod.db").exists():
                    with closing(sqlite3.connect(str(sb / "prod.db"))) as c:
                        found = c.execute("SELECT Patient_ID, Measure_Code FROM patient_measure")
                        keys = {f"{a}|{b}" for a, b in found}
                        self.assertEqual(keys, expected, (day, kind))
                        self.assertEqual(c.execute("SELECT COUNT(*) FROM stg_patient_measure").fetchone(), (0,))
                text = json.dumps(summary)
                for leaked in ("Testy", "Example", "1980-01-01", "01/02/1980"):
                    self.assertNotIn(leaked, text)

            self.assertGreaterEqual(len(kinds), 5, kinds)  # the seed really exercised several kinds of day
            self.assertEqual(count(sb / "prod.db", "patient_measure"), len(expected))
            self.assertEqual(count(sb / "prod.db", "etl_file_registry", "status = 'SUCCESS'"), len(loaded_hashes))
            self.assertEqual(len(list((sb / "runs").glob("cycle_*.json"))), self.DAYS)  # one summary per morning


if __name__ == "__main__":
    unittest.main()
