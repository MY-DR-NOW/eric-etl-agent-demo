"""Who is asking: a label from a list kept outside the repo, from the signed-in user or the trusted proxy, never from typed text."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from watch import identity  # noqa: E402

PROXY_ENV = {"ERIC_TRUSTED_PROXY": "10.1.2.3"}


class ApproversFileTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "approvers.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_names_are_lowered_and_labels_are_checked(self) -> None:
        self.path.write_text(
            json.dumps({"approvers": {"Alice": "Amaan", "bob": "Vaibhavi", "eve": "x; DROP", "dan": 5}}),
            encoding="utf-8",
        )
        self.assertEqual(identity.load_approvers(self.path), {"alice": "Amaan", "bob": "Vaibhavi"})

    def test_missing_or_broken_list_means_nobody_can_approve(self) -> None:
        self.assertEqual(identity.load_approvers(None), {})
        self.assertEqual(identity.load_approvers(self.path), {})
        self.path.write_text("not json", encoding="utf-8")
        self.assertEqual(identity.load_approvers(self.path), {})
        self.path.write_text(json.dumps({"approvers": ["a"]}), encoding="utf-8")
        self.assertEqual(identity.load_approvers(self.path), {})

    def test_the_list_is_found_through_a_setting(self) -> None:
        self.path.write_text(json.dumps({"approvers": {"alice": "Amaan"}}), encoding="utf-8")
        self.assertEqual(identity.approvers_from_env({"ERIC_APPROVERS_FILE": str(self.path)}), {"alice": "Amaan"})
        self.assertEqual(identity.approvers_from_env({}), {})


class WhoTest(unittest.TestCase):
    people = {"alice": "Amaan", "bob": "Vaibhavi"}

    def test_os_mode_uses_the_signed_in_user(self) -> None:
        self.assertEqual(identity.who(self.people, "os", user="Alice", env={}).label, "Amaan")
        self.assertEqual(identity.who(self.people, "os", user="mallory", env={}).label, "")

    def test_a_header_is_ignored_in_os_mode(self) -> None:
        w = identity.who(self.people, "os", headers={"X-Forwarded-User": "bob"}, user="mallory", env={})
        self.assertEqual(w.label, "")

    def test_proxy_mode_believes_the_header_only_from_the_trusted_address(self) -> None:
        h = {"x-forwarded-user": "Bob"}
        self.assertEqual(identity.who(self.people, "proxy", "10.1.2.3", h, PROXY_ENV).label, "Vaibhavi")
        self.assertEqual(identity.who(self.people, "proxy", "10.9.9.9", h, PROXY_ENV).label, "")  # spoofed sender
        self.assertEqual(identity.who(self.people, "proxy", "10.1.2.3", h, {}).label, "")  # no trusted address set
        self.assertEqual(identity.who(self.people, "proxy", "10.1.2.3", {}, PROXY_ENV).label, "")  # no header

    def test_the_header_name_can_be_changed(self) -> None:
        env = {**PROXY_ENV, "ERIC_PROXY_USER_HEADER": "X-User"}
        self.assertEqual(identity.who(self.people, "proxy", "10.1.2.3", {"X-User": "alice"}, env).label, "Amaan")
        self.assertEqual(identity.who(self.people, "proxy", "10.1.2.3", {"X-Forwarded-User": "alice"}, env).label, "")

    def test_an_odd_mode_setting_falls_back_to_os(self) -> None:
        self.assertEqual(identity.mode_of({"ERIC_AUTH": "anything"}), "os")
        self.assertEqual(identity.mode_of({"ERIC_AUTH": "Proxy"}), "proxy")
        self.assertEqual(identity.mode_of({}), "os")


if __name__ == "__main__":
    unittest.main()
