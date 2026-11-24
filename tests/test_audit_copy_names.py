"""The audit copy skips lines whose table name is a file name (such as task_list.txt), counts them, and still refuses anything else."""

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_watch import TABLES, line  # noqa: E402
from tools import refresh_audit_copy  # noqa: E402

NOW = datetime(2026, 11, 24, 12, 0)


class SkipNonTableNamesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.src = self.dir / "events_latest.jsonl"
        self.dest = self.dir / "copies"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write_src(self, lines: list) -> None:
        self.src.write_text(
            "\n".join(x if isinstance(x, str) else json.dumps(x) for x in lines) + "\n", encoding="utf-8"
        )

    def copies(self) -> list:
        return sorted(self.dest.glob("events_*.jsonl")) if self.dest.exists() else []

    def test_file_name_lines_are_skipped_and_the_rest_is_saved(self) -> None:
        good = [line("2026-11-23 23:24:00", t) for t in TABLES]
        bad = [line("2026-11-23 23:18:46", "task_list.txt"), line("2026-11-23 23:21:52", "task_list.txt")]
        self.write_src(good + bad)
        self.assertEqual(refresh_audit_copy.refresh(self.src, self.dest, NOW), 0)
        (copy,) = self.copies()
        text = copy.read_text(encoding="utf-8")
        self.assertNotIn("task_list.txt", text)
        self.assertEqual(len([x for x in text.splitlines() if x.strip()]), len(good))

    def test_skipped_count_is_reported_without_the_name(self) -> None:
        import contextlib
        import io

        self.write_src([line("2026-11-23 23:24:00", TABLES[0]), line("2026-11-23 23:18:46", "task_list.txt")])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            refresh_audit_copy.refresh(self.src, self.dest, NOW)
        self.assertIn("skipped 1 line(s) with a non-table name", out.getvalue())
        self.assertNotIn("task_list.txt", out.getvalue())

    def test_too_many_file_name_lines_refuse_the_copy(self) -> None:
        many = [line("2026-11-23 23:24:00", TABLES[0])] + [
            line("2026-11-23 23:18:46", "task_list.txt") for _ in range(refresh_audit_copy.MAX_NAME_LINES_SKIPPED + 1)
        ]
        self.write_src(many)
        self.assertEqual(refresh_audit_copy.refresh(self.src, self.dest, NOW), 2)
        self.assertEqual(self.copies(), [])

    def test_any_other_bad_line_still_refuses_the_whole_copy(self) -> None:
        self.write_src(
            [line("2026-11-23 23:24:00", TABLES[0]), line("2026-11-23 23:18:46", "task_list.txt"), "this is not json"]
        )
        self.assertEqual(refresh_audit_copy.refresh(self.src, self.dest, NOW), 2)
        self.assertEqual(self.copies(), [])

    def test_sign_in_or_server_like_names_are_still_refused(self) -> None:
        for name in ("user@host", "john.smith", "server.corp.local"):
            with self.subTest(name=name):
                self.write_src([line("2026-11-23 23:24:00", TABLES[0]), line("2026-11-23 23:18:46", name)])
                self.assertEqual(refresh_audit_copy.refresh(self.src, self.dest, NOW), 2)
                self.assertEqual(self.copies(), [])

    def test_a_missing_table_name_is_not_skipped(self) -> None:
        obj = dict(line("2026-11-23 23:24:00", TABLES[0]))
        del obj["table_name"]
        self.write_src([line("2026-11-23 23:24:00", TABLES[0]), json.dumps(obj)])
        self.assertEqual(refresh_audit_copy.refresh(self.src, self.dest, NOW), 2)
        self.assertEqual(self.copies(), [])


if __name__ == "__main__":
    unittest.main()
