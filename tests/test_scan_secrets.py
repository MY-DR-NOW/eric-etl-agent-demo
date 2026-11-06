from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from tools.scan_secrets import main, scan_file


class ScanSecretsTest(unittest.TestCase):
    def test_flags_secret_without_printing_value(self) -> None:
        value = "hunter" + "2xyz"  # built at runtime so this file itself stays clean
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "settings.py"
            p.write_text("DB_PASS" + "WORD = '" + value + "'\n", encoding="utf-8")
            self.assertEqual(scan_file(p), [(1, "password assignment")])
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main([str(p)]), 1)
            self.assertNotIn(value, err.getvalue())

    def test_clean_file_passes(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "ok.py"
            p.write_text("ETL_DB_PATH=\nAs_Of_Date = '2026-11-05'\n", encoding="utf-8")
            self.assertEqual(scan_file(p), [])


if __name__ == "__main__":
    unittest.main()
