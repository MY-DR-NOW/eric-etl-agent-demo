"""Team feed: only the listed copies are published, the static team page answers the fixed questions with no script,
and the scorecard and the web tool read the same feed folder. Nothing here reads a shared folder or the network."""

import html
import json
import shutil
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_pulse import snap  # noqa: E402
from tools import pulse as run_pulse  # noqa: E402
from tools import team_page  # noqa: E402
from tools import weekly_scorecard  # noqa: E402
from tools import web  # noqa: E402
from watch import ask  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def seed(root: Path) -> dict:
    pulse = root / "sandbox" / "pulse"
    pulse.mkdir(parents=True)
    s = snap()
    (pulse / "latest.json").write_text(json.dumps({"snapshot": s, "status": {}, "alerts": []}), encoding="utf-8")
    (pulse / "history.jsonl").write_text(
        json.dumps({"now": s["now"], "worst": "OK", "alerts": [], "new": [], "mail": "nothing new to send"}) + "\n",
        encoding="utf-8",
    )
    (pulse / "control_room.html").write_text("<html>room</html>", encoding="utf-8")
    return s


class FeedTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "eric"
        self.root.mkdir()

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp.name, ignore_errors=True)

    def test_publish_feed_copies_only_the_listed_files(self) -> None:
        seed(self.root)
        shadow = self.root / "sandbox" / "shadow"
        shadow.mkdir(parents=True)
        (shadow / "outcomes.jsonl").write_text("{}\n", encoding="utf-8")
        (shadow / "days.jsonl").write_text("{}\n", encoding="utf-8")  # shadow day records are never published
        share = self.root / "share"
        share.mkdir()
        copied = run_pulse.publish_feed(self.root, share)
        feed = share / "feed"
        for name in ("latest.json", "history.jsonl", "control_room.html", "outcomes.jsonl", "team.html"):
            self.assertIn(name, copied)
            self.assertTrue((feed / name).exists(), name)
        self.assertFalse((feed / "days.jsonl").exists())
        self.assertFalse((feed / "would_have_done.jsonl").exists())  # not seeded, so not copied

    def test_team_page_answers_the_fixed_questions_without_script(self) -> None:
        seed(self.root)
        page = team_page.page(team_page.load(self.root))
        for q in ask.QUESTIONS:
            self.assertIn(html.escape(q, quote=True), page)
        self.assertNotIn("<script", page.lower())
        self.assertIn("control_room.html", page)
        self.assertIn("No model is used", page)

    def test_team_page_says_so_when_there_is_no_check(self) -> None:
        page = team_page.page(team_page.load(self.root))
        self.assertIn("No check yet", page)

    def test_scorecard_reads_the_feed_folder(self) -> None:
        s = seed(self.root)
        feed = self.root / "feed"
        shutil.copytree(str(self.root / "sandbox" / "pulse"), str(feed))
        subject, body = weekly_scorecard.build(self.root / "elsewhere", date.fromisoformat(s["now"][:10]), feed)
        self.assertIn("Checks run: 1", body)
        self.assertTrue(subject.startswith("ERIC weekly scorecard"))

    def test_web_tool_reads_the_feed_folder(self) -> None:
        seed(self.root)
        feed = self.root / "feed"
        shutil.copytree(str(self.root / "sandbox" / "pulse"), str(feed))
        self.assertIsNone(web.load_context(self.root / "empty"))
        self.assertIsNotNone(web.load_context(self.root / "empty", feed))

    def test_heartbeat_task_files_are_in_place(self) -> None:
        bat = (ROOT / "tools" / "run_heartbeat.bat").read_text(encoding="utf-8")
        self.assertIn("tools\\heartbeat.py", bat)
        self.assertIn("ERIC_HEARTBEAT_BOARD", bat)
        ps1 = (ROOT / "tools" / "install_heartbeat_task.ps1").read_text(encoding="utf-8")
        self.assertIn("Register-ScheduledTask", ps1)
        self.assertNotIn("sharepoint", ps1.lower())


if __name__ == "__main__":
    unittest.main()
