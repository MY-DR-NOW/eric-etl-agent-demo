"""Storage headroom: a strict reader of the storage monitor's daily summary, off until a folder is named, never shows a host name."""

import dataclasses
import json
import shutil
import sys
import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_ask import make_root  # noqa: E402
from tests.test_pulse import snap  # noqa: E402
from tools import control_room  # noqa: E402
from tools import pulse as run_pulse  # noqa: E402
from tools import web  # noqa: E402
from watch import ask  # noqa: E402
from watch import pulse as rules  # noqa: E402
from watch import storage  # noqa: E402

HOST = "VMHOST01"


def summary(
    day: str = "2026-12-13", database: str = "database|PROD|WARN|512000|1024000|600000|2048|250|120|400000|"
) -> str:
    return (
        "Daily storage summary\n\nsome text\n\nSTORAGE DASHBOARD DATA\n"
        "format=epic-storage-summary/1\n"
        f"date={day}\noverall=WARN\n"
        f"{database}\n"
        f"disk|{HOST}|C:\\|OK|204800|102400|102400|\n"
        "END DATA\n"
    )


def write_eml(folder: Path, name: str, text: str) -> Path:
    msg = EmailMessage()
    msg["Subject"] = "Daily storage summary"
    msg.set_content(text)
    p = folder / name
    p.write_bytes(bytes(msg))
    return p


class ParseTest(unittest.TestCase):
    def test_a_good_block(self) -> None:
        r = storage.parse_text(summary())
        self.assertEqual(r["date"], "2026-12-13")
        self.assertEqual(r["overall"], "WARN")
        d = r["databases"][0]
        self.assertEqual(
            (d["name"], d["used_gb"], d["max_gb"], d["pct_used"], d["days_to_full"]), ("PROD", 500.0, 1000.0, 50.0, 250)
        )
        self.assertEqual(d["growth_gb_per_day"], 2.0)
        k = r["disks"][0]
        self.assertEqual((k["volume"], k["free_gb"], k["size_gb"]), ("C:\\", 100.0, 200.0))

    def test_the_host_name_never_comes_through(self) -> None:
        r = storage.parse_text(summary())
        self.assertNotIn(HOST, json.dumps(r))
        self.assertNotIn(HOST, " ".join(storage.headroom_lines(r)))

    def test_unknown_numbers_stay_unknown(self) -> None:
        r = storage.parse_text(summary(database="database|PROD|OK|512000|-|600000|-|-|120|400000|"))
        d = r["databases"][0]
        self.assertIsNone(d["max_gb"])
        self.assertIsNone(d["days_to_full"])
        self.assertIn("days to full not known", storage.headroom_lines(r)[0])

    def test_a_damaged_summary_is_refused_not_guessed(self) -> None:
        for bad in (
            summary(database="database|PROD|OK|51x|1024000|600000|2048|250|120|400000|"),  # not a number
            summary(database="database|PROD|OK|512000|1024000"),  # too few fields
            summary(database="database||OK|512000|1024000|600000|2048|250|120|400000|"),  # no name
            summary(day="12/13/2026"),  # no valid date
            summary().replace("END DATA\n", ""),  # cut
            "no block at all",
        ):
            with self.assertRaises(storage.StorageError):
                storage.parse_text(bad)

    def test_only_the_last_block_counts(self) -> None:
        old = summary(day="2026-12-01")
        r = storage.parse_text("quoted earlier:\n" + old + "\n" + summary(day="2026-12-13"))
        self.assertEqual(r["date"], "2026-12-13")


class ReadTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp.name, ignore_errors=True)

    def test_off_without_a_folder_and_empty_is_not_known(self) -> None:
        self.assertIsNone(storage.read_latest(None))
        self.assertIsNone(storage.read_latest(self.dir))
        self.assertIsNone(storage.read_latest(self.dir / "missing"))

    def test_newest_file_wins_and_a_damaged_newest_falls_back(self) -> None:
        write_eml(self.dir, "summary_2026-12-12.eml", summary(day="2026-12-12"))
        write_eml(self.dir, "summary_2026-12-13.eml", summary(day="2026-12-13"))
        self.assertEqual(storage.read_latest(self.dir)["date"], "2026-12-13")  # type: ignore[index]
        write_eml(self.dir, "summary_2026-12-14.eml", "garbled")
        self.assertEqual(storage.read_latest(self.dir)["date"], "2026-12-13")  # type: ignore[index]

    def test_other_files_and_big_files_are_ignored(self) -> None:
        (self.dir / "notes.eml").write_text(summary(), encoding="utf-8")
        self.assertIsNone(storage.read_latest(self.dir))
        big = self.dir / "summary_2026-12-14.eml"
        big.write_bytes(b"x" * (storage.MAX_BYTES + 1))
        self.assertIsNone(storage.read_latest(self.dir))


class UseTest(unittest.TestCase):
    def test_ask_answers_with_facts_source_and_date(self) -> None:
        root = make_root("ok_weekday")
        try:
            ctx = web.load_context(Path(root.name))
            assert ctx is not None
            ctx = dataclasses.replace(ctx, storage=storage.parse_text(summary(day="2026-11-30")))
            a = ask.answer("How many days of storage space are left?", ctx)
            self.assertTrue(a.known)
            self.assertTrue(any("250 days to full" in f for f in a.facts))
            self.assertIn("2026-11-30", a.source)
            self.assertNotIn(HOST, a.text + " ".join(a.facts))
            self.assertIn("3 days old", a.text)  # the fixture day is 2026-12-03
        finally:
            root.cleanup()

    def test_ask_still_says_not_known_when_not_connected(self) -> None:
        root = make_root("ok_weekday")
        try:
            ctx = web.load_context(Path(root.name))
            assert ctx is not None
            a = ask.answer("How many days of storage space are left?", ctx)
            self.assertFalse(a.known)
            self.assertIn("Not known", a.text)
        finally:
            root.cleanup()

    def test_control_room_card_both_ways(self) -> None:
        s = snap()
        alerts = rules.judge(s, [], {})
        status = rules.process_status(s, alerts)

        def room(reading: object) -> str:
            return control_room.build(
                s,
                alerts,
                status,
                [],
                {},
                run_pulse.facts(s),
                rules.rules_with({}),
                storage=reading,  # type: ignore[arg-type]
            )

        self.assertIn("Not connected yet", room(None))
        page = room(storage.parse_text(summary()))
        self.assertIn("Storage headroom", page)
        self.assertIn("250 days to full", page)
        self.assertNotIn(HOST, page)

    def test_the_feed_carries_the_parsed_summary_only(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        try:
            root = Path(tmp.name) / "eric"
            pulse_dir = root / "sandbox" / "pulse"
            pulse_dir.mkdir(parents=True)
            (pulse_dir / "latest.json").write_text(
                json.dumps({"snapshot": snap(), "status": {}, "alerts": []}), encoding="utf-8"
            )
            share = Path(tmp.name) / "share"
            share.mkdir()
            copied = run_pulse.publish_feed(root, share, storage.parse_text(summary()))
            self.assertIn("storage.json", copied)
            text = (share / "feed" / "storage.json").read_text(encoding="utf-8")
            self.assertNotIn(HOST, text)
            ctx = web.load_context(root / "elsewhere", share / "feed")
            assert ctx is not None
            self.assertEqual(ctx.storage["date"], "2026-12-13")  # type: ignore[index]
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
