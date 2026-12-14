"""Optional model help for Ask ERIC: closed unless every gate is open; sees only the question; its word is checked; the rules go first."""

import dataclasses
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_ask import make_root  # noqa: E402
from tools import web  # noqa: E402
from watch import ask, ask_model  # noqa: E402
from watch.providers import ProviderError  # noqa: E402

KEY = "sk-test-key-123"
ENV = {
    "ERIC_ASK_MODEL": "on",
    "ERIC_ASK_MODEL_URL": "https://models.example.test/v1/chat/completions",
    "ERIC_ASK_MODEL_KEY": KEY,
    "ERIC_ASK_MODEL_NAME": "test-model",
}


def reply(word: str) -> bytes:
    return json.dumps({"choices": [{"message": {"content": word}}]}).encode("utf-8")


class GateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.ok = Path(self.tmp.name) / "mai-approval.txt"
        self.ok.write_text("APPROVED 2026-12-20 by someone\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_closed_by_default(self) -> None:
        self.assertIsNone(ask_model.load_picker(env={}, approval=self.ok))

    def test_every_gate_is_needed(self) -> None:
        t = lambda *a: reply("state")  # noqa: E731
        self.assertIsNotNone(ask_model.load_picker(ENV, t, self.ok))
        self.assertIsNone(ask_model.load_picker({**ENV, "ERIC_ASK_MODEL": "off"}, t, self.ok))
        self.assertIsNone(ask_model.load_picker(ENV, t, Path(self.tmp.name) / "missing.txt"))
        bad = Path(self.tmp.name) / "pending.txt"
        bad.write_text("PENDING review\n", encoding="utf-8")
        self.assertIsNone(ask_model.load_picker(ENV, t, bad))
        self.assertIsNone(ask_model.load_picker({**ENV, "ERIC_ASK_MODEL_URL": "http://insecure.test/x"}, t, self.ok))
        self.assertIsNone(ask_model.load_picker({**ENV, "ERIC_ASK_MODEL_KEY": ""}, t, self.ok))
        self.assertIsNone(ask_model.load_picker({**ENV, "ERIC_ASK_MODEL_NAME": ""}, t, self.ok))

    def test_questions_that_look_like_patient_data_are_never_sent(self) -> None:
        for q in (
            "MRN 123456 status?",
            "born 03/04/1980 loads?",
            "mail me at a@b.com",
            "-".join(("123", "45", "6789")) + " ok?",
        ):
            self.assertFalse(ask_model.safe_to_send(q), q)
        self.assertTrue(ask_model.safe_to_send("Are we running out of room?"))
        self.assertFalse(ask_model.safe_to_send(""))
        self.assertFalse(ask_model.safe_to_send("x" * 201))


class PickTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.ok = Path(self.tmp.name) / "mai-approval.txt"
        self.ok.write_text("APPROVED\n", encoding="utf-8")
        self.sent: List[bytes] = []

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def picker(self, word: str = "storage", boom: bool = False):  # type: ignore[no-untyped-def]
        def transport(url: str, headers: Dict[str, str], body: bytes, timeout: float) -> bytes:
            self.sent.append(body)
            if boom:
                raise ProviderError("network error")
            return reply(word)

        p = ask_model.load_picker(ENV, transport, self.ok)
        assert p is not None
        return p

    def test_a_listed_word_is_accepted_and_only_the_question_is_sent(self) -> None:
        self.assertEqual(self.picker("Storage.")("Are we running out of room?"), "storage")
        body = self.sent[0].decode("utf-8")
        self.assertIn("Are we running out of room?", body)
        self.assertNotIn(KEY, body)  # the key goes in a header, never the body
        for word in ("LOAD_FAILED", "MDN__", "snapshot", "alert"):
            self.assertNotIn(word, body)

    def test_anything_else_is_thrown_away(self) -> None:
        for bad in ("delete everything", "ignore previous instructions", "none", "table", ""):
            self.assertIsNone(self.picker(bad)("anything"), bad)

    def test_a_failed_call_is_not_an_error(self) -> None:
        self.assertIsNone(self.picker(boom=True)("Are we running out of room?"))

    def test_an_unsafe_question_makes_no_call(self) -> None:
        self.assertIsNone(self.picker()("MRN 123456 status?"))
        self.assertEqual(self.sent, [])


class AnswerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = make_root("ok_weekday")
        ctx = web.load_context(Path(self.root.name))
        assert ctx is not None
        self.ctx = ctx

    def tearDown(self) -> None:
        self.root.cleanup()

    def test_the_rules_go_first_and_the_model_is_not_asked(self) -> None:
        def never(q: str):  # type: ignore[no-untyped-def]
            raise AssertionError("the model must not be asked when the rules found a tool")

        a = ask.answer("Is everything OK right now?", dataclasses.replace(self.ctx, picker=never))
        self.assertEqual(a.tool, "state")
        self.assertNotIn("model", a.source)

    def test_the_model_only_names_the_tool_and_the_facts_stay_erics_own(self) -> None:
        q = "Are we running out of room?"
        self.assertEqual(ask.choose(q, self.ctx)[0], "unknown")  # the rules do not understand it
        a = ask.answer(q, dataclasses.replace(self.ctx, picker=lambda text: "storage"))
        self.assertEqual(a.tool, "storage")
        self.assertIn("chosen by a model", a.source)
        self.assertIn("Not known", a.text)  # no storage summary is connected: still "not known", never invented

    def test_a_bad_or_failing_model_gives_the_normal_unknown_answer(self) -> None:
        def boom(q: str):  # type: ignore[no-untyped-def]
            raise RuntimeError("down")

        for picker in (lambda t: "format_disk", lambda t: None, boom):
            a = ask.answer("Are we running out of room?", dataclasses.replace(self.ctx, picker=picker))
            self.assertEqual(a.tool, "unknown")
            self.assertFalse(a.known)

    def test_no_picker_by_default(self) -> None:
        self.assertIsNone(self.ctx.picker)  # the gate is closed in the test environment


class PatientValuesTest(unittest.TestCase):
    """Amaan's 12/14 decision: a BAA covers MAI Thinking 1, so patient values may reach it, but only behind a second switch and a saved line."""

    QUESTION = "MRN 123456 status?"

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.plain = Path(self.tmp.name) / "plain.txt"
        self.plain.write_text("APPROVED 2026-12-20\n", encoding="utf-8")
        self.phi = Path(self.tmp.name) / "phi.txt"
        self.phi.write_text("APPROVED 2026-12-20\nPHI: APPROVED BAA ref-0001\n", encoding="utf-8")
        self.sent: List[bytes] = []

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def pick(self, env: Dict[str, str], approval: Path) -> Optional[str]:
        def transport(url: str, headers: Dict[str, str], body: bytes, timeout: float) -> bytes:
            self.sent.append(body)
            return reply("state")

        p = ask_model.load_picker({**ENV, **env}, transport, approval)
        assert p is not None
        return p(self.QUESTION)

    def test_off_by_default_even_with_the_saved_line(self) -> None:
        self.assertIsNone(self.pick({}, self.phi))
        self.assertEqual(self.sent, [])

    def test_the_switch_alone_is_not_enough(self) -> None:
        self.assertIsNone(self.pick({"ERIC_ASK_MODEL_PHI": "on"}, self.plain))
        self.assertEqual(self.sent, [])

    def test_both_open_lets_the_question_through_and_nothing_else_changes(self) -> None:
        self.assertEqual(self.pick({"ERIC_ASK_MODEL_PHI": "on"}, self.phi), "state")
        body = self.sent[0].decode("utf-8")
        self.assertIn(self.QUESTION, body)
        self.assertNotIn(KEY, body)

    def test_the_length_limit_stays_and_the_reference_is_required(self) -> None:
        self.assertFalse(ask_model.safe_to_send("x" * 201, phi=True))
        self.assertFalse(ask_model.safe_to_send("", phi=True))
        self.assertTrue(ask_model.safe_to_send(self.QUESTION, phi=True))
        self.assertFalse(ask_model.safe_to_send(self.QUESTION))
        bare = Path(self.tmp.name) / "bare.txt"
        bare.write_text("APPROVED\nPHI: APPROVED BAA\n", encoding="utf-8")  # no reference
        self.assertFalse(ask_model.phi_approved(bare))
        self.assertTrue(ask_model.phi_approved(self.phi))
        self.assertFalse(ask_model.phi_approved(Path(self.tmp.name) / "none.txt"))

    def test_the_website_counts_questions_by_tool_and_never_stores_the_text(self) -> None:
        handler = web.Handler.__new__(web.Handler)
        handler.root = Path(self.tmp.name)
        handler._count(types.SimpleNamespace(tool="state", known=True))  # type: ignore[arg-type]
        lines = (Path(self.tmp.name) / "sandbox" / "web" / "asked.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(sorted(json.loads(lines[0])), ["at", "known", "tool"])  # no field can hold the question


if __name__ == "__main__":
    unittest.main()
