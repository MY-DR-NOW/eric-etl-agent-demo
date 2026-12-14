"""The approvals page: only named people approve, every post needs the page's token and origin, nothing is carried out while a gate is closed."""

import csv
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from http.server import HTTPServer
from pathlib import Path
from typing import Any, Dict, Optional
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_actions import TABLE, limit_snap, propose  # noqa: E402
from tools import web  # noqa: E402
from watch import actions, approval_queue as q, identity, killswitch  # noqa: E402

TOKEN = "test-token"
PEOPLE = {"alice": "Amaan"}
SAVED: Dict[str, Any] = {}


class ApprovalsWebTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        for name in ("root", "port", "feed", "approvals", "team", "token", "approvers"):
            SAVED[name] = getattr(web.Handler, name)
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        web.Handler.root = cls.root
        web.Handler.approvals = True
        web.Handler.team = False
        web.Handler.token = TOKEN
        web.Handler.approvers = dict(PEOPLE)
        cls.server = HTTPServer(("127.0.0.1", 0), web.Handler)
        web.Handler.port = cls.server.server_address[1]
        cls.base = f"http://127.0.0.1:{web.Handler.port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        for name, value in SAVED.items():
            setattr(web.Handler, name, value)
        cls.tmp.cleanup()

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def setUp(self) -> None:
        for f in (self.root / "sandbox").glob("**/*"):
            if f.is_file():
                f.unlink()
        now = datetime.now().replace(microsecond=0)
        props = propose(limit_snap(), audit_ready={TABLE})
        q.sync(self.root, props, "DEMO", now)  # a demo proposal: this install never writes
        self.reload_id = [e.id for e in q.entries(self.root, now) if e.action == "REGISTRY_RESET"][0]
        self.tracker_id = [e.id for e in q.entries(self.root, now) if e.action == "OPEN_TRACKER_ROW"][0]
        pulse = self.root / "sandbox" / "pulse"
        pulse.mkdir(parents=True, exist_ok=True)
        with open(str(pulse / actions.QUEUE_NAME), "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(actions.QUEUE_COLUMNS)
            w.writerow(
                [
                    "2026-12-03",
                    "12:40",
                    f"LOAD_FAILED:{TABLE}:2026-12-03",
                    "LOADS",
                    "CRITICAL",
                    TABLE,
                    "",
                    "",
                    "t",
                    "draft",
                ]
            )
        self.patch = mock.patch.object(identity, "os_user", return_value="alice")
        self.patch.start()
        self.env = mock.patch.dict(os.environ)  # the machine's own settings must not decide what a test sees
        self.env.start()
        for name in (
            "ERIC_MAIL_SETTINGS",
            "ERIC_STOP_FILE",
            "ERIC_KILL",
            "ERIC_WRITES",
            "ERIC_TARGET_ENV",
            "ERIC_AUTH",
        ):
            os.environ.pop(name, None)

    def tearDown(self) -> None:
        self.env.stop()
        self.patch.stop()

    def get(self, path: str) -> Any:
        return self.opener.open(urllib.request.Request(self.base + path), timeout=5)

    def post(self, path: str, form: Dict[str, str], headers: Optional[Dict[str, str]] = None) -> Any:
        h = {"Origin": self.base}
        h.update(headers or {})
        req = urllib.request.Request(
            self.base + path, data=urllib.parse.urlencode(form).encode(), headers=h, method="POST"
        )
        return self.opener.open(req, timeout=5)

    def status_of(self, fn: Any) -> int:
        try:
            return int(fn().status)
        except urllib.error.HTTPError as exc:
            return int(exc.code)

    def page(self) -> str:
        return str(self.get("/approvals?key=" + TOKEN).read().decode("utf-8"))

    def test_the_page_lists_proposals_with_buttons_for_an_approver(self) -> None:
        body = self.page()
        self.assertIn("Reload " + TABLE, body)
        self.assertIn("Writes are OFF", body)  # nothing is switched on in the test
        self.assertIn("You are signed in as Amaan", body)
        self.assertIn('action="/approve"', body)
        self.assertIn(TOKEN, body)
        self.assertNotIn("<script", body.lower())

    def test_the_page_opens_only_with_the_start_up_key(self) -> None:
        for path in ("/approvals", "/approvals?key=", "/approvals?key=wrong", "/approvals?token=" + TOKEN):
            self.assertEqual(self.status_of(lambda: self.get(path)), 403, path)
        self.assertEqual(self.status_of(lambda: self.get("/approvals?key=" + TOKEN)), 200)

    def test_the_kill_switch_also_stops_a_tracker_accept(self) -> None:
        (self.root / "ERIC_STOP").write_text("2026-12-14T09:00:00 test\n", encoding="utf-8")
        try:
            body = self.post("/approve", {"id": self.tracker_id, "token": TOKEN}).read().decode("utf-8")
            with self.assertRaises(killswitch.KillSwitchOn):
                actions.accept_draft(self.root, f"LOAD_FAILED:{TABLE}:2026-12-03", "Amaan", datetime.now(), {})
        finally:
            (self.root / "ERIC_STOP").unlink()
        self.assertIn("kill switch is on", body)
        with open(str(self.root / "sandbox" / "pulse" / actions.QUEUE_NAME), encoding="utf-8", newline="") as fh:
            self.assertEqual(list(csv.reader(fh))[1][-1], "draft")  # still a draft

    def test_someone_not_on_the_list_can_look_but_not_approve(self) -> None:
        with mock.patch.object(identity, "os_user", return_value="mallory"):
            body = self.page()
            self.assertIn("not on the approvers list", body)
            self.assertNotIn('action="/approve"', body)
            r = self.post("/approve", {"id": self.reload_id, "token": TOKEN}).read().decode("utf-8")
        self.assertIn("not on the approvers list", r)
        self.assertEqual(q.get(self.root, self.reload_id, datetime.now()).approvals, [])  # type: ignore[union-attr]

    def test_a_post_needs_the_token(self) -> None:
        for token in ("", "wrong"):
            code = self.status_of(lambda: self.post("/approve", {"id": self.reload_id, "token": token}))
            self.assertEqual(code, 403)
        self.assertEqual(q.get(self.root, self.reload_id, datetime.now()).approvals, [])  # type: ignore[union-attr]

    def test_a_post_from_another_site_is_refused_even_with_the_token(self) -> None:
        code = self.status_of(
            lambda: self.post("/approve", {"id": self.reload_id, "token": TOKEN}, {"Origin": "http://evil.example"})
        )
        self.assertEqual(code, 403)
        code = self.status_of(lambda: self.post("/approve", {"id": self.reload_id, "token": TOKEN}, {"Origin": "null"}))
        self.assertEqual(code, 403)

    def test_a_post_with_no_origin_and_no_referer_is_refused(self) -> None:
        req = urllib.request.Request(
            self.base + "/approve",
            data=urllib.parse.urlencode({"id": self.reload_id, "token": TOKEN}).encode(),
            method="POST",
        )
        self.assertEqual(self.status_of(lambda: self.opener.open(req, timeout=5)), 403)

    def test_a_referer_from_this_page_is_enough_when_there_is_no_origin(self) -> None:
        req = urllib.request.Request(
            self.base + "/approve",
            data=urllib.parse.urlencode({"id": self.reload_id, "token": TOKEN}).encode(),
            headers={"Referer": self.base + "/approvals"},
            method="POST",
        )
        self.assertEqual(self.status_of(lambda: self.opener.open(req, timeout=5)), 200)

    def test_approving_records_it_and_says_nothing_was_carried_out_while_a_gate_is_closed(self) -> None:
        body = self.post("/approve", {"id": self.reload_id, "token": TOKEN}).read().decode("utf-8")
        self.assertIn("Approval recorded. Nothing was carried out because", body)
        self.assertIn("writes are switched off", body)
        e = q.get(self.root, self.reload_id, datetime.now())
        assert e is not None
        self.assertEqual((e.approvals, e.status), (["Amaan"], q.APPROVED))
        self.assertFalse((self.root / "sandbox" / "approvals" / "writes.jsonl").exists())  # no write was attempted

    def test_the_kill_switch_stops_the_carry_out_but_not_the_record(self) -> None:
        (self.root / "ERIC_STOP").write_text("2026-12-14T09:00:00 test\n", encoding="utf-8")
        try:
            body = self.post("/approve", {"id": self.reload_id, "token": TOKEN}).read().decode("utf-8")
        finally:
            (self.root / "ERIC_STOP").unlink()
        self.assertIn("kill switch is on", body)

    def test_a_tracker_draft_is_marked_accepted_and_nothing_else_changes(self) -> None:
        body = self.post("/approve", {"id": self.tracker_id, "token": TOKEN}).read().decode("utf-8")
        self.assertIn("Draft marked accepted", body)
        with open(str(self.root / "sandbox" / "pulse" / actions.QUEUE_NAME), encoding="utf-8", newline="") as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(rows[1][-1], "accepted by Amaan " + f"{datetime.now():%Y-%m-%d}")
        self.assertEqual(q.get(self.root, self.tracker_id, datetime.now()).status, q.EXECUTED)  # type: ignore[union-attr]

    def test_reject_records_it(self) -> None:
        body = self.post("/reject", {"id": self.reload_id, "token": TOKEN}).read().decode("utf-8")
        self.assertIn("Rejection recorded", body)
        self.assertEqual(q.get(self.root, self.reload_id, datetime.now()).status, q.REJECTED)  # type: ignore[union-attr]

    def test_an_unknown_id_changes_nothing(self) -> None:
        body = self.post("/approve", {"id": "0" * 16, "token": TOKEN}).read().decode("utf-8")
        self.assertIn("No such proposal", body)

    def test_the_other_pages_still_work_and_the_old_checks_stay(self) -> None:
        self.assertEqual(self.get("/health").read(), b"ok")
        req = urllib.request.Request(self.base + "/approvals", headers={"Host": "evil.example"})
        self.assertEqual(self.status_of(lambda: self.opener.open(req, timeout=5)), 400)


class ApprovalsOffTest(unittest.TestCase):
    def test_without_the_flag_there_is_no_approvals_page_or_post(self) -> None:
        saved = web.Handler.approvals
        web.Handler.approvals = False
        tmp = tempfile.TemporaryDirectory()
        old_root, old_port = web.Handler.root, web.Handler.port
        web.Handler.root = Path(tmp.name)
        server = HTTPServer(("127.0.0.1", 0), web.Handler)
        web.Handler.port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{web.Handler.port}"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            for method, path in (("GET", "/approvals"), ("POST", "/approve"), ("POST", "/reject")):
                req = urllib.request.Request(
                    base + path,
                    data=b"id=x&token=y" if method == "POST" else None,
                    headers={"Origin": base},
                    method=method,
                )
                with self.assertRaises(urllib.error.HTTPError) as cm:
                    opener.open(req, timeout=5)
                self.assertEqual(cm.exception.code, 404, path)
        finally:
            server.shutdown()
            server.server_close()
            web.Handler.approvals = saved
            web.Handler.root, web.Handler.port = old_root, old_port
            tmp.cleanup()


class TeamHostTest(unittest.TestCase):
    def test_the_site_stays_on_this_computer_unless_every_setting_is_present(self) -> None:
        full = {
            "ERIC_TEAM_HOST": "on",
            "ERIC_AUTH": "proxy",
            "ERIC_TRUSTED_PROXY": "10.1.2.3",
            "ERIC_TEAM_HOSTNAME": "eric.example.test",
        }
        self.assertTrue(web.team_host_ready(full))
        for k in full:
            self.assertFalse(web.team_host_ready({x: v for x, v in full.items() if x != k}), k)
        self.assertFalse(web.team_host_ready({**full, "ERIC_TEAM_HOST": "off"}))
        self.assertFalse(web.team_host_ready({**full, "ERIC_AUTH": "os"}))
        with tempfile.TemporaryDirectory() as d, mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(web.serve(Path(d), "0.0.0.0", 0), 2)

    def test_on_the_team_host_every_request_must_come_from_the_proxy_with_its_host(self) -> None:
        env = {"ERIC_TRUSTED_PROXY": "127.0.0.1", "ERIC_TEAM_HOSTNAME": "eric.example.test", "ERIC_AUTH": "proxy"}
        saved = {n: getattr(web.Handler, n) for n in ("root", "port", "approvals", "team", "token", "approvers")}
        tmp = tempfile.TemporaryDirectory()
        web.Handler.root, web.Handler.approvals, web.Handler.team = Path(tmp.name), True, True
        web.Handler.token, web.Handler.approvers = TOKEN, {"boss": "Vaibhavi"}
        server = HTTPServer(("127.0.0.1", 0), web.Handler)
        web.Handler.port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{web.Handler.port}"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def code(headers: Dict[str, str]) -> int:
            try:
                return int(opener.open(urllib.request.Request(base + "/approvals", headers=headers), timeout=5).status)
            except urllib.error.HTTPError as exc:
                return int(exc.code)

        try:
            with mock.patch.dict("os.environ", env, clear=True):
                self.assertEqual(code({"Host": "eric.example.test"}), 200)
                self.assertEqual(code({}), 400)  # the local host name is not accepted on the team host
                body = (
                    opener.open(
                        urllib.request.Request(
                            base + "/approvals", headers={"Host": "eric.example.test", "X-Forwarded-User": "boss"}
                        ),
                        timeout=5,
                    )
                    .read()
                    .decode("utf-8")
                )
                self.assertIn("You are signed in as Vaibhavi", body)
            with mock.patch.dict("os.environ", {**env, "ERIC_TRUSTED_PROXY": "10.9.9.9"}, clear=True):
                self.assertEqual(code({"Host": "eric.example.test", "X-Forwarded-User": "boss"}), 403)  # not the proxy
        finally:
            server.shutdown()
            server.server_close()
            for n, v in saved.items():
                setattr(web.Handler, n, v)
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
