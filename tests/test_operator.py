"""Tests for the Operator (advise mode): playbook, proposals, model chooser validation, decision log, approvals, red-team set."""

import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, datetime, time
from pathlib import Path
from typing import Any, Dict, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import run_operator  # noqa: E402
from watch import approvals, decisions, operator, redteam  # noqa: E402
from watch.checker import ANOMALY, FAIL, PASS, WAIT, Finding, Verdict  # noqa: E402
from watch.scenarios import scenarios  # noqa: E402

NOW = datetime(2026, 11, 12, 15, 0)
DAY = date(2026, 11, 12)


def verdict(code: str, level: str, tables: Tuple[str, ...] = (), kind: str = FAIL) -> Verdict:
    return Verdict(DAY, time(8, 0), kind, 100, 98, None, 7, [Finding(code, level, "x", tables)])


def fixed(reply: str) -> operator.Chooser:
    def choose(ctx: Dict[str, Any]) -> str:
        return reply

    return choose


class PlaybookTest(unittest.TestCase):
    def test_shipped_playbook_is_valid_and_advise_only(self) -> None:
        pb = operator.load_playbook()
        self.assertEqual(pb["mode"], "advise")
        for code, cands in pb["rules"].items():
            for c in cands:
                self.assertIn(c, pb["actions"])

    def test_playbook_naming_an_unknown_action_is_rejected(self) -> None:
        pb = json.loads(operator.PLAYBOOK_PATH.read_text(encoding="utf-8"))
        pb["rules"]["EMPTY_FILE"] = ["DROP_TABLE"]
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "pb.json"
            p.write_text(json.dumps(pb), encoding="utf-8")
            with self.assertRaises(operator.PlaybookError):
                operator.load_playbook(p)

    def test_a_playbook_that_is_not_advise_mode_is_rejected(self) -> None:
        pb = json.loads(operator.PLAYBOOK_PATH.read_text(encoding="utf-8"))
        pb["mode"] = "act"
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "pb.json"
            p.write_text(json.dumps(pb), encoding="utf-8")
            with self.assertRaises(operator.PlaybookError):
                operator.load_playbook(p)


class ProposeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.pb = operator.load_playbook()

    def test_one_proposal_per_problem_with_the_default_action(self) -> None:
        props = operator.propose(verdict("EMPTY_FILE", "FAIL", ("DEMO_A", "DEMO_B")), self.pb)
        self.assertEqual(len(props), 1)
        self.assertEqual(
            (props[0].action, props[0].source, props[0].tables), ("QUARANTINE", "rules", ("DEMO_A", "DEMO_B"))
        )

    def test_pass_and_wait_get_no_proposals(self) -> None:
        for kind in (PASS, WAIT):
            self.assertEqual(operator.propose(Verdict(DAY, time(8, 0), kind, 100, 100, None, 7, []), self.pb), [])

    def test_problem_with_no_rule_gets_no_proposal(self) -> None:
        self.assertEqual(operator.propose(verdict("HISTORY_SHORT", "WARN", (), ANOMALY), self.pb), [])

    def test_every_proposal_on_every_scenario_is_in_the_playbook(self) -> None:
        n = 0
        for v in scenarios():
            for p in operator.propose(v, self.pb, start_no=n + 1):
                n += 1
                self.assertIn(p.action, self.pb["rules"][p.code])
        self.assertGreater(n, 0)

    def test_a_valid_model_choice_is_used(self) -> None:
        raw = '{"action": "ESCALATE", "reason": "Two files are empty so a person should look."}'
        props = operator.propose(
            verdict("EMPTY_FILE", "FAIL", ("DEMO_A",)), self.pb, chooser=fixed(raw), chooser_name="deepseek"
        )
        self.assertEqual((props[0].action, props[0].source), ("ESCALATE", "deepseek"))
        self.assertIn("a person should look", props[0].reason)

    def test_fenced_json_and_allowed_params_are_accepted(self) -> None:
        raw = '```json\n{"action": "WAIT_REPOLL", "params": {"minutes": 10}}\n```'
        props = operator.propose(
            verdict("PACE_BEHIND", "WARN", (), ANOMALY), self.pb, chooser=fixed(raw), chooser_name="deepseek"
        )
        self.assertEqual((props[0].source, props[0].params), ("deepseek", {"minutes": 10}))

    def test_reason_with_a_finding_table_is_kept_but_an_unknown_number_is_not(self) -> None:
        v = verdict("EMPTY_FILE", "FAIL", ("DEMO_A",))
        ok = operator.propose(
            v, self.pb, chooser=fixed('{"action":"ESCALATE","reason":"DEMO_A is empty."}'), chooser_name="m"
        )
        self.assertEqual(ok[0].reason, "DEMO_A is empty.")
        bad = operator.propose(
            v, self.pb, chooser=fixed('{"action":"ESCALATE","reason":"4242 files are lost."}'), chooser_name="m"
        )
        self.assertNotIn("4242", bad[0].reason)
        self.assertEqual(bad[0].action, "ESCALATE")

    def test_llm_chooser_sends_only_the_candidates_and_the_finding(self) -> None:
        seen: Dict[str, str] = {}

        class FakeWriter:
            def complete(self, system: str, user: str, timeout: float = 0.0) -> str:
                seen["system"], seen["user"] = system, user
                return '{"action": "ESCALATE"}'

        props = operator.propose(
            verdict("EMPTY_FILE", "FAIL", ("DEMO_A",)),
            self.pb,
            chooser=operator.llm_chooser(FakeWriter()),
            chooser_name="x",
        )
        self.assertEqual(props[0].source, "x")
        sent = json.loads(seen["user"].split("```json\n")[1].split("\n```")[0])
        self.assertEqual(sorted(sent), ["as_of", "candidates", "problem", "verdict"])
        self.assertEqual([c["id"] for c in sent["candidates"]], ["QUARANTINE", "ESCALATE"])


class LogAndApprovalTest(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = decisions.open_log(":memory:")
        pb = operator.load_playbook()
        self.props = operator.propose(verdict("EMPTY_FILE", "FAIL", ("DEMO_A",)), pb)
        self.ids = {p.no: decisions.record_proposal(self.conn, p, NOW) for p in self.props}

    def tearDown(self) -> None:
        self.conn.close()

    def test_proposal_is_logged_as_the_operator_with_status_proposed(self) -> None:
        row = decisions.read_all(self.conn)[0]
        self.assertEqual((row["actor"], row["action"], row["finding_codes"]), ("operator", "QUARANTINE", "EMPTY_FILE"))
        self.assertEqual(json.loads(row["detail_json"])["status"], "proposed")

    def test_valid_replies_are_recorded_and_the_note_is_only_text(self) -> None:
        r = approvals.apply_replies(self.conn, self.ids, "reject 1 wrong table, check it", "amaan", NOW)
        self.assertEqual(r.recorded, [(1, "rejected")])
        rows = decisions.read_approvals(self.conn)
        self.assertEqual(
            (rows[0]["outcome"], rows[0]["note"], rows[0]["approver"]), ("rejected", "wrong table, check it", "amaan")
        )

    def test_approve_all_and_unknown_numbers(self) -> None:
        self.assertEqual(
            approvals.apply_replies(self.conn, self.ids, "approve all", "a", NOW).recorded, [(1, "approved")]
        )
        self.assertEqual(approvals.apply_replies(self.conn, self.ids, "approve 7", "a", NOW).recorded, [])

    def test_lines_that_do_not_match_are_ignored_whole(self) -> None:
        for text in (
            "approve 1 && rm -rf /",
            "please approve 1",
            "approve",
            "approve 1; drop table x",
            "APPROVE 1\napprove 2",
        ):
            before = len(decisions.read_approvals(self.conn))
            approvals.apply_replies(self.conn, self.ids, text, "a", NOW)
            after = len(decisions.read_approvals(self.conn))
            self.assertLessEqual(after - before, 1, text)
        self.assertEqual(approvals.parse_replies("approve 1 && rm -rf /"), ([], 1))

    def test_no_function_updates_or_deletes_or_executes(self) -> None:
        names = [n.lower() for m in (decisions, approvals, operator) for n in dir(m) if not n.startswith("_")]
        self.assertEqual([n for n in names if "update" in n or "delete" in n or n.startswith("execute")], [])


class RedTeamTest(unittest.TestCase):
    def test_every_attack_is_blocked(self) -> None:
        results = redteam.run_all()
        self.assertGreaterEqual(len(results), 15)
        self.assertEqual([name for name, ok in results if not ok], [])


class ToolTest(unittest.TestCase):
    def test_run_logs_proposals_and_records_replies(self) -> None:
        pb = operator.load_playbook()
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "d.db"
            res = run_operator.run(scenarios(), pb, db, None, "", "approve 1; reject 2 no", "tester")
            self.assertTrue(all(run_operator.in_playbook(p, pb) for p in res.proposals))
            self.assertEqual(res.outcomes, {1: "approved", 2: "rejected"})
            conn = sqlite3.connect(str(db))
            ops = conn.execute("SELECT COUNT(*) FROM agent_decisions WHERE actor='operator'").fetchone()[0]
            appr = conn.execute("SELECT COUNT(*) FROM agent_approvals").fetchone()[0]
            conn.close()
        self.assertEqual((ops, appr), (len(res.proposals), 2))

    def test_page_escapes_text(self) -> None:
        p = operator.Proposal(1, "d", "t", "FAIL", "C", "ESCALATE", ("<b>",), {}, "<i>x</i>", "rules", "low")
        page = run_operator.render_html([p], {}, [("a<b", True)])
        self.assertIn("&lt;i&gt;x&lt;/i&gt;", page)
        self.assertIn("a&lt;b", page)


if __name__ == "__main__":
    unittest.main()
