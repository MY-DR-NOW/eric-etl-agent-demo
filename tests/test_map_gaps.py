"""Map gaps: the map file is checked, and tables with nothing recorded are listed by name only."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_ask import make_root  # noqa: E402
from tools import map_gaps  # noqa: E402


class MapGapsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_a_bad_map_file_is_reported(self) -> None:
        bad = self.dir / "map.json"
        bad.write_text(json.dumps({"tables": {"t1": {"owner": "<script>"}}}), encoding="utf-8")
        out = io.StringIO()
        with redirect_stdout(out):
            code = map_gaps.main(["--map", str(bad)], root=self.dir)
        self.assertEqual(code, 1)
        self.assertIn("map NOT valid", out.getvalue())

    def test_recorded_tables_are_not_gaps(self) -> None:
        m = self.dir / "map.json"
        m.write_text(json.dumps({"tables": {"alpha": {"owner": "ETL owner"}}}), encoding="utf-8")
        regimes = self.dir / "regimes.json"
        regimes.write_text(json.dumps({"regimes": []}), encoding="utf-8")
        self.assertEqual(map_gaps.gaps(["Alpha", "Beta"], m, regimes), ["Beta"])

    def test_lists_names_from_the_latest_check(self) -> None:
        root = make_root("ok_weekday")
        try:
            out = io.StringIO()
            with redirect_stdout(out):
                code = map_gaps.main([], root=Path(root.name))
            self.assertEqual(code, 0)
            self.assertIn("map valid", out.getvalue())
            self.assertIn("with nothing recorded", out.getvalue())
        finally:
            root.cleanup()

    def test_no_check_means_exit_2(self) -> None:
        with redirect_stdout(io.StringIO()):
            self.assertEqual(map_gaps.main([], root=self.dir), 2)


if __name__ == "__main__":
    unittest.main()
