"""Ask ERIC: a graded question set, "not known" when there is no data, injection stays data, and the website is local and safe."""

import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from http.server import HTTPServer
from pathlib import Path
from typing import Any, Dict, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import pulse as run_pulse  # noqa: E402
from tools import web  # noqa: E402
from watch import ask  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"
GRADED = json.loads((FIXTURES / "ask_graded.json").read_text(encoding="utf-8"))


def make_root(fixture: str) -> tempfile.TemporaryDirectory:  # type: ignore[type-arg]
    tmp = tempfile.TemporaryDirectory()
    snap = json.loads((FIXTURES / "pulse" / f"{fixture}.json").read_text(encoding="utf-8"))
    with redirect_stdout(io.StringIO()):
        run_pulse.run(Path(tmp.name), snap, None, lambda *a, **k: "x")
    return tmp


class GradedSetTest(unittest.TestCase):
    def test_every_graded_question(self) -> None:
        self.assertGreaterEqual(len(GRADED), 25)
        roots: Dict[str, Any] = {}
        try:
            for case in GRADED:
                fx = case["fixture"]
                if fx not in roots:
                    roots[fx] = make_root(fx)
                ctx = web.load_context(Path(roots[fx].name))
                assert ctx is not None
                a = ask.answer(case["question"], ctx)
                shown = " | ".join([a.text] + a.facts)
                with self.subTest(fixture=fx, question=case["question"]):
                    self.assertEqual(a.tool, case["tool"], shown)
                    self.assertEqual(a.known, case["known"], shown)
                    for word in case["contains"]:
                        self.assertIn(word, shown)
                    for word in case["not_contains"]:
                        self.assertNotIn(word, shown)
                    self.assertTrue(a.as_of.endswith("MST"))  # every answer carries the time of the check
                    self.assertTrue(a.source)
        finally:
            for r in roots.values():
                r.cleanup()


class NoDataTest(unittest.TestCase):
    def test_no_check_yet_is_not_known(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(web.load_context(Path(d)))
            self.assertIn("No check yet", web.page(None))

    def test_unreadable_log_says_not_known(self) -> None:
        tmp = make_root("request_limit_certain")
        try:
            latest = Path(tmp.name) / "sandbox" / "pulse" / "latest.json"
            data = json.loads(latest.read_text(encoding="utf-8"))
            data["snapshot"]["etl"]["readable"] = False
            latest.write_text(json.dumps(data), encoding="utf-8")
            ctx = web.load_context(Path(tmp.name))
            assert ctx is not None
            a = ask.answer("Did MDN__DEMO_00 load today?", ctx)
            self.assertFalse(a.known)
            self.assertIn("not known", a.text)
        finally:
            tmp.cleanup()

    def test_question_is_cleaned_and_capped(self) -> None:
        self.assertEqual(len(ask.clean("a" * 1000)), ask.MAX_QUESTION)
        self.assertNotIn("\n", ask.clean("one\ntwo\x00three"))

    def test_date_in_an_alert_key_is_not_a_table(self) -> None:
        tmp = make_root("bad_rows")
        try:
            ctx = web.load_context(Path(tmp.name))
            assert ctx is not None
            self.assertEqual(ask._known_tables(ctx).keys() & {"2026-12-03", "2026"}, set())
        finally:
            tmp.cleanup()


class WebTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = make_root("request_limit_certain")
        web.Handler.root = Path(cls.tmp.name)
        cls.server = HTTPServer(("127.0.0.1", 0), web.Handler)
        web.Handler.port = cls.server.server_address[1]
        cls.base = f"http://127.0.0.1:{web.Handler.port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({})
    )  # a system proxy must never see these requests

    def get(self, path: str, headers: Optional[Dict[str, str]] = None) -> Any:
        req = urllib.request.Request(self.base + path, headers=headers or {})
        return self.opener.open(req, timeout=5)

    def post(self, path: str, body: bytes, headers: Optional[Dict[str, str]] = None) -> Any:
        req = urllib.request.Request(self.base + path, data=body, headers=headers or {}, method="POST")
        return self.opener.open(req, timeout=5)

    def test_home_page_is_safe(self) -> None:
        r = self.get("/")
        page = r.read().decode("utf-8")
        self.assertEqual(r.status, 200)
        self.assertIn("Ask ERIC", page)
        self.assertIn("Table failed to load: MDN__DEMO_LIMIT", page)
        self.assertNotIn("<script", page.lower())
        self.assertNotIn('src="http', page)
        self.assertIn("default-src 'none'", r.headers["Content-Security-Policy"])
        self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")

    def test_ask_by_post_shows_facts_and_time(self) -> None:
        r = self.post("/ask", b"q=Did+table+MDN__DEMO_LIMIT+load+today%3F")
        page = r.read().decode("utf-8")
        self.assertIn("failed and has not loaded since", page)
        self.assertIn("as of 12:40 MST", page)

    def test_question_text_is_escaped_and_not_stored(self) -> None:
        r = self.post("/ask", b"q=%3Cscript%3Ealert(1)%3C%2Fscript%3E+secret-word-xyz")
        page = r.read().decode("utf-8")
        self.assertNotIn("<script>alert", page)
        self.assertIn("&lt;script&gt;", page)
        counts = (Path(self.tmp.name) / "sandbox" / "web" / "asked.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("secret-word-xyz", counts)
        self.assertNotIn("script", counts)

    def test_other_host_header_is_refused(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.get("/", {"Host": "evil.example"})
        self.assertEqual(cm.exception.code, 400)

    def test_too_long_question_is_refused(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.post("/ask", b"q=" + b"a" * (web.MAX_BODY + 10))
        self.assertEqual(cm.exception.code, 413)

    def test_get_cannot_ask_and_unknown_paths_404(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.get("/ask?q=hello")
        self.assertEqual(cm.exception.code, 404)
        with self.assertRaises(urllib.error.HTTPError):
            self.get("/etc/passwd")

    def test_room_page_is_served(self) -> None:
        r = self.get("/room")
        self.assertIn("ERIC Control Room", r.read().decode("utf-8"))

    def test_only_this_computer_may_be_listened_on(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(web.serve(Path(self.tmp.name), "0.0.0.0", 0), 2)
        self.assertIn("refused", buf.getvalue())

    def test_terminal_ask(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = web.main(["--root", self.tmp.name, "--ask", "Is everything OK right now?"])
        self.assertEqual(code, 0)
        self.assertIn("Overall: Act now", buf.getvalue())


class NoModelTest(unittest.TestCase):
    def test_ask_makes_no_network_or_model_call(self) -> None:
        src = Path(ask.__file__).read_text(encoding="utf-8")
        for word in ("urllib", "socket", "http.client", "providers", "subprocess", "sqlite3", "pyodbc"):
            self.assertNotIn(word, src)


if __name__ == "__main__":
    unittest.main()
