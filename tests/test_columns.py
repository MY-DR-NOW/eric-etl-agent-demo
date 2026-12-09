"""Column drift (P7): off unless both VM settings are set; the first line only; names only; one reference per day."""

import json
import os
import sys
import tempfile
import time
import unittest
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_pulse import DAY, snap  # noqa: E402
from tools import pulse as run_pulse  # noqa: E402
from tools import pulse_collect  # noqa: E402
from watch import mailer  # noqa: E402
from watch import pulse as rules  # noqa: E402

NAME = "MDN__DEMO_COLS__2026_12_03_07_52_10.txt"


def inbox_with(content: bytes, name: str = NAME, table: str = "MDN__DEMO_COLS", caboodle: bool = False) -> Path:
    """The downloader's layout: root/<table>/<file>, or root/Caboodle/<table>/<file>. Returns the root."""
    root = Path(tempfile.mkdtemp())
    table_dir = root / "Caboodle" / table if caboodle else root / table
    table_dir.mkdir(parents=True)
    (table_dir / name).write_bytes(content)
    return root


def table_file(root: Path, table: str = "MDN__DEMO_COLS", caboodle: bool = False) -> Path:
    return (root / "Caboodle" / table / NAME) if caboodle else (root / table / NAME)


def today_mtime(path: Path) -> None:
    ts = datetime.combine(date.fromisoformat(DAY), datetime.min.time()).replace(hour=9).timestamp()
    os.utime(path, (ts, ts))


def headers_snap(columns: List[str], names_ok: bool = True, table: str = "MDN__DEMO_COLS") -> Dict[str, Any]:
    base = snap()
    base["headers"] = {
        "readable": True,
        "files": {table: {"count": len(columns), "names_ok": names_ok, "columns": columns if names_ok else []}},
    }
    return base


class CollectorTest(unittest.TestCase):
    def test_off_by_default_and_the_snapshot_is_unchanged(self) -> None:
        now = datetime.fromisoformat(DAY + "T08:30:00")
        self.assertNotIn("headers", pulse_collect.collect(now, env={}))
        self.assertNotIn("headers", pulse_collect.collect(now, env={"ERIC_READ_HEADERS": "1"}))
        self.assertNotIn("headers", pulse_collect.collect(now, env={"ERIC_INBOX_DIR": "x"}))

    def test_reads_names_from_the_first_line_only(self) -> None:
        folder = inbox_with(b"ID^NAME^VALUE\nSECRET_VALUE_123^x^y\n")
        today_mtime(table_file(folder))
        out = pulse_collect.read_headers(folder, date.fromisoformat(DAY))
        info = out["files"]["MDN__DEMO_COLS"]
        self.assertEqual(info["columns"], ["ID", "NAME", "VALUE"])
        self.assertTrue(info["names_ok"])
        self.assertNotIn("SECRET_VALUE_123", json.dumps(out))

    def test_a_name_that_is_not_a_column_name_is_counted_not_kept(self) -> None:
        folder = inbox_with(b"ID^bad;name<b>^OK\n")
        today_mtime(table_file(folder))
        info = pulse_collect.read_headers(folder, date.fromisoformat(DAY))["files"]["MDN__DEMO_COLS"]
        self.assertEqual(info["count"], 3)
        self.assertFalse(info["names_ok"])
        self.assertEqual(info["columns"], [])

    def test_files_from_other_days_are_ignored(self) -> None:
        folder = inbox_with(b"ID^NAME\n")
        old = time.mktime(datetime(2026, 12, 1, 9, 0).timetuple())
        os.utime(table_file(folder), (old, old))
        self.assertEqual(pulse_collect.read_headers(folder, date.fromisoformat(DAY))["files"], {})

    def test_each_table_folder_is_read(self) -> None:
        folder = inbox_with(b"ID^NAME\n")
        other = folder / "MDN__OTHER_TABLE"
        other.mkdir()
        (other / "MDN__OTHER_TABLE__2026_12_03_07_52_10.txt").write_bytes(b"A^B\n")
        today_mtime(table_file(folder))
        today_mtime(other / "MDN__OTHER_TABLE__2026_12_03_07_52_10.txt")
        files = pulse_collect.read_headers(folder, date.fromisoformat(DAY))["files"]
        self.assertEqual(sorted(files), ["MDN__DEMO_COLS", "MDN__OTHER_TABLE"])
        self.assertEqual(files["MDN__OTHER_TABLE"]["columns"], ["A", "B"])

    def test_caboodle_tables_are_read_under_their_own_prefix(self) -> None:
        folder = inbox_with(b"ID^NAME\n", caboodle=True)
        today_mtime(table_file(folder, caboodle=True))
        files = pulse_collect.read_headers(folder, date.fromisoformat(DAY))["files"]
        self.assertEqual(list(files), ["Caboodle/MDN__DEMO_COLS"])
        self.assertEqual(files["Caboodle/MDN__DEMO_COLS"]["columns"], ["ID", "NAME"])

    def test_files_directly_in_the_root_are_not_read(self) -> None:
        folder = Path(tempfile.mkdtemp())
        (folder / NAME).write_bytes(b"ID^NAME\n")
        today_mtime(folder / NAME)
        self.assertEqual(pulse_collect.read_headers(folder, date.fromisoformat(DAY))["files"], {})

    def test_logs_and_temp_folders_are_skipped(self) -> None:
        folder = inbox_with(b"ID^NAME\n")
        today_mtime(table_file(folder))
        for skip in ("logs", "_temp"):
            (folder / skip).mkdir()
            (folder / skip / NAME).write_bytes(b"X^Y\n")
            today_mtime(folder / skip / NAME)
        files = pulse_collect.read_headers(folder, date.fromisoformat(DAY))["files"]
        self.assertEqual(list(files), ["MDN__DEMO_COLS"])

    def test_the_read_stops_at_the_file_limit(self) -> None:
        folder = inbox_with(b"ID^NAME\n")
        other = folder / "MDN__OTHER_TABLE"
        other.mkdir()
        (other / "MDN__OTHER_TABLE__2026_12_03_07_52_10.txt").write_bytes(b"A^B\n")
        today_mtime(table_file(folder))
        today_mtime(other / "MDN__OTHER_TABLE__2026_12_03_07_52_10.txt")
        old_limit = pulse_collect.MAX_FILES
        pulse_collect.MAX_FILES = 1
        try:
            out = pulse_collect.read_headers(folder, date.fromisoformat(DAY))
        finally:
            pulse_collect.MAX_FILES = old_limit
        self.assertTrue(out["truncated"])
        self.assertEqual(len(out["files"]), 1)


class RuleTest(unittest.TestCase):
    def test_changed_names_give_one_alert_with_added_and_removed(self) -> None:
        s = headers_snap(["ID", "NAME", "NEW_COL"])
        alerts = rules.judge(s, [], {}, (), {"MDN__DEMO_COLS": ["ID", "NAME", "OLD_COL"]})
        cols = [a for a in alerts if a.key.startswith("COLUMNS")]
        self.assertEqual(len(cols), 1)
        self.assertIn("Added: NEW_COL", cols[0].detail)
        self.assertIn("Removed: OLD_COL", cols[0].detail)
        self.assertEqual(cols[0].level, rules.WARN)

    def test_same_names_no_alert_and_unknown_table_no_alert(self) -> None:
        s = headers_snap(["ID", "NAME"])
        self.assertEqual(
            [a for a in rules.judge(s, [], {}, (), {"MDN__DEMO_COLS": ["ID", "NAME"]}) if a.key.startswith("COLUMNS")],
            [],
        )
        self.assertEqual([a for a in rules.judge(s, [], {}, (), {}) if a.key.startswith("COLUMNS")], [])

    def test_names_not_ok_never_alert(self) -> None:
        s = headers_snap([], names_ok=False)
        alerts = rules.judge(s, [], {}, (), {"MDN__DEMO_COLS": ["ID"]})
        self.assertEqual([a for a in alerts if a.key.startswith("COLUMNS")], [])


class DailyReferenceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.settings = mailer.MailSettings("file", (), ("PULSE",), "")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def state(self) -> Dict[str, Any]:
        return json.loads((self.root / "sandbox" / "pulse" / "state.json").read_text(encoding="utf-8"))

    def keys(self) -> List[str]:
        latest = json.loads((self.root / "sandbox" / "pulse" / "latest.json").read_text(encoding="utf-8"))
        return [a["key"].split(":")[0] for a in latest["alerts"]]

    def test_the_alert_stays_all_day_and_rolls_forward_the_next_day(self) -> None:
        # Day 1 (DAY): normal names are recorded.
        run_pulse.run(self.root, headers_snap(["ID", "NAME"]), self.settings, lambda *a: None)
        # Day 2: the names change. Alert on the first run, and still on the second run the same day.
        day2 = "2026-12-04"
        changed = headers_snap(["ID", "NAME", "NEW_COL"])
        changed["now"] = day2 + "T08:30:00"
        run_pulse.run(self.root, changed, self.settings, lambda *a: None)
        self.assertIn("COLUMNS", self.keys())
        changed["now"] = day2 + "T08:45:00"
        run_pulse.run(self.root, changed, self.settings, lambda *a: None)
        self.assertIn("COLUMNS", self.keys())
        # Day 3: the new names are the normal ones now, so no alert.
        day3 = changed.copy()
        day3["now"] = "2026-12-05T08:30:00"
        run_pulse.run(self.root, day3, self.settings, lambda *a: None)
        self.assertNotIn("COLUMNS", self.keys())

    def test_a_table_with_bad_rows_today_is_not_taken_as_the_new_normal(self) -> None:
        run_pulse.run(self.root, headers_snap(["ID", "NAME"]), self.settings, lambda *a: None)  # normal day
        bad = headers_snap(["ID", "BROKEN"])
        bad["now"] = "2026-12-04T08:30:00"
        bad["etl"]["loaded"] = [
            {"ts": "2026-12-04 07:40:00", "table": "MDN__DEMO_COLS", "src": 5, "stg": 5, "final": 0, "bad": 5}
        ]
        run_pulse.run(self.root, bad, self.settings, lambda *a: None)
        self.assertEqual(self.state()["header_latest"], {"MDN__DEMO_COLS": ["ID", "NAME"]})

    def test_the_state_keeps_names_not_values(self) -> None:
        run_pulse.run(self.root, headers_snap(["ID", "NAME"]), self.settings, lambda *a: None)
        self.assertEqual(self.state()["header_latest"], {"MDN__DEMO_COLS": ["ID", "NAME"]})

    def test_column_drift_drill_shows_the_alert(self) -> None:
        from tools import drill

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "sandbox" / "drill"
            drill.run_drill("column_drift", root, date(2026, 12, 10), lambda *a: None)
            latest = json.loads((root / "sandbox" / "pulse" / "latest.json").read_text(encoding="utf-8"))
            self.assertIn("COLUMNS", [a["key"].split(":")[0] for a in latest["alerts"]])


if __name__ == "__main__":
    unittest.main()
