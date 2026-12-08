"""ETL phone push (P3): off by default, CRITICAL only, once per problem, retried after a failure, and the topic never leaks."""

import json
import sys
import tempfile
import urllib.error
import unittest
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_pulse import DAY, snap  # noqa: E402
from tools import pulse as run_pulse  # noqa: E402
from watch import mailer  # noqa: E402
from watch import push  # noqa: E402

TOPIC = "abcdefghijklmnopqrstuvwxyz0123456789"  # fake, 36 characters


class FakeResp:
    status = 200

    def __enter__(self) -> "FakeResp":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None


class Recorder:
    def __init__(self, fail: bool = False) -> None:
        self.calls: List[Dict[str, str]] = []
        self.fail = fail

    def sender(self, title: str, body: str, priority: str) -> tuple:
        self.calls.append({"title": title, "body": body, "priority": priority})
        return (not self.fail), ("HTTP 500" if self.fail else "HTTP 200")


class PushTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.topic_file = self.root / "topic.txt"
        self.topic_file.write_text(TOPIC + "\n", encoding="utf-8")
        self.settings = mailer.MailSettings("file", (), ("PULSE",), "")
        self.rec = Recorder()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def cfg(self, **over: Any) -> Dict[str, Any]:
        base = {
            "enabled": True,
            "topic_file": str(self.topic_file),
            "server": "https://ntfy.example.invalid",
            "levels": ["CRITICAL"],
        }
        base.update(over)
        return base

    def go(self, s: Dict[str, Any], sender: Any = None) -> None:
        run_pulse.run(self.root, s, self.settings, lambda smtp, to, text: None, None, False, sender or self.rec.sender)

    def all_text(self) -> str:
        parts = []
        for p in (self.root / "sandbox").rglob("*"):
            if p.is_file():
                parts.append(p.read_text(encoding="utf-8", errors="replace"))
        return "\n".join(parts)

    def test_off_by_default_and_no_settings_file(self) -> None:
        cfg = push.load_push_settings(self.root / "missing.json")
        self.assertFalse(cfg["enabled"])
        self.assertIsNone(push.make_sender(cfg))

    def test_repo_default_settings_keep_push_off(self) -> None:
        cfg = push.load_push_settings()
        self.assertFalse(cfg["enabled"])
        self.assertIsNone(push.make_sender(cfg))

    def test_only_critical_is_pushed_once_per_problem(self) -> None:
        bad = snap(etl={"failed": [{"ts": DAY + " 07:52:10", "table": "MDN__DEMO_LIMIT", "cause": "REQUEST_LIMIT"}]})
        self.go(bad)
        self.go(bad)
        self.assertEqual(len(self.rec.calls), 1)
        self.assertIn("CRITICAL", self.rec.calls[0]["title"])
        self.assertIn("Cause: REQUEST_LIMIT", self.rec.calls[0]["body"])

    def test_a_warning_is_not_pushed(self) -> None:
        warn = snap(
            etl={
                "loaded": [
                    {"ts": DAY + " 07:40:00", "table": "MDN__DEMO_ROWS", "src": 5, "stg": 5, "final": 0, "bad": 5}
                ]
            }
        )
        self.go(warn)
        self.assertEqual(self.rec.calls, [])

    def test_a_failed_push_is_retried_next_run(self) -> None:
        bad = snap(lock={"present": True, "label": "morning", "started": DAY + "T07:30:00", "mtime": DAY + "T13:00:00"})
        failing = Recorder(fail=True)
        self.go(bad, failing.sender)
        self.go(bad, self.rec.sender)
        self.assertEqual(len(self.rec.calls), 1)

    def test_title_is_at_most_160_characters(self) -> None:
        title, body = push.push_text("x" * 400, "detail", "todo", "", drill=False)
        self.assertLessEqual(len(title), 160)
        title_drill, _ = push.push_text("x" * 400, "detail", "todo", "", drill=True)
        self.assertLessEqual(len(title_drill), 160)
        self.assertTrue(title_drill.startswith("[DRILL] "))

    def test_topic_never_appears_in_any_output(self) -> None:
        self.go(
            snap(lock={"present": True, "label": "morning", "started": DAY + "T07:30:00", "mtime": DAY + "T13:00:00"})
        )
        self.assertNotIn(TOPIC, self.all_text())
        self.assertNotIn(TOPIC, json.dumps(self.rec.calls))

    def test_send_failure_reason_never_holds_the_topic(self) -> None:
        def opener(req: Any, timeout: int = 30) -> Any:
            self.assertIn(TOPIC, req.full_url)  # the topic is used, only in the URL
            raise urllib.error.URLError(f"no route to {req.full_url}")

        sender = push.make_sender(self.cfg(), opener=opener)
        ok, reason = sender("t", "b", "5")
        self.assertFalse(ok)
        self.assertEqual(reason, "URLError")
        self.assertNotIn(TOPIC, reason)

    def test_success_path_posts_to_the_topic_url(self) -> None:
        seen: List[str] = []

        def opener(req: Any, timeout: int = 30) -> Any:
            seen.append(req.full_url)
            return FakeResp()

        sender = push.make_sender(self.cfg(), opener=opener)
        self.assertEqual(sender("t", "b", "5"), (True, "HTTP 200"))
        self.assertEqual(seen, ["https://ntfy.example.invalid/" + TOPIC])

    def test_bad_settings_are_refused(self) -> None:
        settings_file = self.root / "eric_mail.json"
        for block in (
            {"enabled": True, "server": "http://ntfy.example.invalid"},
            {"enabled": "yes"},
            {"levels": ["WARN"]},
            {"topic_file": 5},
        ):
            with self.subTest(block=block):
                settings_file.write_text(json.dumps({"push": block}), encoding="utf-8")
                with self.assertRaises(ValueError):
                    push.load_push_settings(settings_file)

    def test_short_or_missing_topic_is_refused(self) -> None:
        self.topic_file.write_text("short\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            push.make_sender(self.cfg())
        with self.assertRaises(ValueError):
            push.make_sender(self.cfg(topic_file=str(self.root / "nope.txt")))

    def test_drill_pushes_are_marked(self) -> None:
        bad = snap(lock={"present": True, "label": "morning", "started": DAY + "T07:30:00", "mtime": DAY + "T13:00:00"})
        run_pulse.run(self.root, bad, self.settings, lambda smtp, to, text: None, None, True, self.rec.sender)
        self.assertTrue(self.rec.calls[0]["title"].startswith("[DRILL] "))


if __name__ == "__main__":
    unittest.main()
