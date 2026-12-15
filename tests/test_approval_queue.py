"""The approval queue: approvals are bound to one proposal, counted by different people, expire, and never carry free text."""

import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_actions import TABLE, limit_snap, propose  # noqa: E402
from watch import approval_queue as q  # noqa: E402

NOW = datetime(2026, 12, 3, 12, 40)
KEY = f"LOAD_FAILED:{TABLE}:2026-12-03"


class QueueTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def make(
        self, env: str = "STG", certain: bool = True, blockers: Optional[List[str]] = None, now: datetime = NOW
    ) -> Any:
        return q.propose(self.root, "REGISTRY_RESET", env, TABLE, KEY, "Reload " + TABLE, certain, blockers or [], now)

    def test_propose_is_idempotent_and_the_id_is_a_hash_of_the_content(self) -> None:
        pid = self.make()
        self.assertIsNotNone(pid)
        self.assertIsNone(self.make())  # same content: no second line
        self.assertEqual(len(q.entries(self.root, NOW)), 1)
        self.assertEqual(pid, q.proposal_id("REGISTRY_RESET", "STG", TABLE, KEY, "2026-12-03"))
        self.assertNotEqual(pid, q.proposal_id("REGISTRY_RESET", "PROD", TABLE, KEY, "2026-12-03"))
        self.assertNotEqual(pid, q.proposal_id("REGISTRY_RESET", "STG", "OTHER", KEY, "2026-12-03"))

    def test_stg_needs_one_approver_and_prod_needs_two_different_ones(self) -> None:
        stg, prod = self.make("STG"), self.make("PROD")
        self.assertEqual(q.approve(self.root, stg, "Amaan", NOW)[0], True)
        self.assertEqual(q.get(self.root, stg, NOW).status, q.APPROVED)  # type: ignore[union-attr]
        self.assertEqual(q.approve(self.root, prod, "Amaan", NOW)[0], True)
        self.assertEqual(q.get(self.root, prod, NOW).status, q.PENDING)  # type: ignore[union-attr]
        ok, why = q.approve(self.root, prod, "Amaan", NOW)  # the same person twice does not count
        self.assertFalse(ok)
        self.assertIn("already", why)
        self.assertEqual(q.approve(self.root, prod, "Vaibhavi", NOW)[0], True)
        self.assertEqual(q.get(self.root, prod, NOW).status, q.APPROVED)  # type: ignore[union-attr]

    def test_dev_needs_one_approver(self) -> None:
        dev = self.make("DEV")
        self.assertEqual(q.get(self.root, dev, NOW).needed, 1)  # type: ignore[union-attr]
        self.assertTrue(q.approve(self.root, dev, "Amaan", NOW)[0])
        self.assertEqual(q.get(self.root, dev, NOW).status, q.APPROVED)  # type: ignore[union-attr]

    def test_no_label_no_approval(self) -> None:
        pid = self.make()
        ok, why = q.approve(self.root, pid, "", NOW)
        self.assertFalse(ok)
        self.assertIn("approvers list", why)
        self.assertFalse(q.reject(self.root, pid, "", NOW)[0])
        self.assertFalse(q.approve(self.root, "0" * 16, "Amaan", NOW)[0])

    def test_a_proposal_that_is_not_certain_can_not_be_approved(self) -> None:
        pid = self.make(certain=False, blockers=["all retries used"])
        ok, why = q.approve(self.root, pid, "Amaan", NOW)
        self.assertFalse(ok)
        self.assertIn("do not all pass", why)

    def test_an_approval_expires_after_four_hours(self) -> None:
        pid = self.make()
        q.approve(self.root, pid, "Amaan", NOW)
        self.assertEqual(q.get(self.root, pid, NOW + timedelta(hours=3, minutes=59)).status, q.APPROVED)  # type: ignore[union-attr]
        self.assertEqual(q.get(self.root, pid, NOW + timedelta(hours=4, minutes=1)).status, q.EXPIRED)  # type: ignore[union-attr]

    def test_a_changed_proposal_starts_again_with_no_approvals(self) -> None:
        pid = self.make(certain=False, blockers=["all retries used"])
        later = NOW + timedelta(minutes=15)
        self.assertEqual(self.make(certain=True, now=later), pid)  # same hash, new facts
        e = q.get(self.root, pid, later)
        assert e is not None
        self.assertTrue(e.certain)
        self.assertEqual(e.approvals, [])
        q.approve(self.root, pid, "Amaan", later)
        again = later + timedelta(minutes=15)
        self.assertIsNone(self.make(certain=True, now=again))  # unchanged: approvals are kept
        self.assertEqual(q.get(self.root, pid, again).approvals, ["Amaan"])  # type: ignore[union-attr]

    def test_reject_and_finish_end_it_for_the_day(self) -> None:
        a, b = (
            self.make("STG"),
            q.propose(
                self.root, "REGISTRY_RESET", "STG", "OTHER_T", "LOAD_FAILED:OTHER_T:2026-12-03", "t", True, [], NOW
            ),
        )
        self.assertTrue(q.reject(self.root, a, "Vaibhavi", NOW)[0])
        self.assertEqual(q.get(self.root, a, NOW).status, q.REJECTED)  # type: ignore[union-attr]
        self.assertFalse(q.approve(self.root, a, "Amaan", NOW)[0])
        self.assertIsNone(self.make())  # a refused proposal is not asked again the same day
        assert b is not None
        q.approve(self.root, b, "Amaan", NOW)
        q.finish(self.root, b, True, "file set to PENDING", NOW)
        self.assertEqual(q.get(self.root, b, NOW).status, q.EXECUTED)  # type: ignore[union-attr]
        self.assertFalse(q.reject(self.root, b, "Amaan", NOW)[0])

    def test_a_new_day_is_a_new_proposal(self) -> None:
        a = self.make()
        b = self.make(now=NOW + timedelta(days=1))
        self.assertNotEqual(a, b)

    def test_bad_names_and_held_tracker_alerts_are_not_queued(self) -> None:
        self.assertIsNone(q.propose(self.root, "REGISTRY_RESET", "STG", "bad table", KEY, "t", True, [], NOW))
        self.assertIsNone(q.propose(self.root, "REGISTRY_RESET", "LIVE", TABLE, KEY, "t", True, [], NOW))
        for held in ("LOCK_STALE::2026-12-03", "BAD_ROWS:2026-12-03:3"):  # the 12/14 decision: not in the tracker yet
            self.assertIsNone(q.propose(self.root, "OPEN_TRACKER_ROW", "STG", "", held, "t", True, [], NOW), held)
        self.assertIsNotNone(q.propose(self.root, "OPEN_TRACKER_ROW", "STG", "", KEY, "t", True, [], NOW))

    def test_a_tracker_row_needs_one_approver_even_in_prod(self) -> None:
        pid = q.propose(self.root, "OPEN_TRACKER_ROW", "PROD", "", KEY, "t", True, [], NOW)
        assert pid is not None
        self.assertEqual(q.get(self.root, pid, NOW).needed, 1)  # type: ignore[union-attr]

    def test_sync_queues_what_the_pulse_proposed_and_nothing_else(self) -> None:
        props = propose(limit_snap(), audit_ready={TABLE})
        self.assertGreaterEqual(q.sync(self.root, props, "DEMO", NOW), 2)  # the reload and the tracker draft
        self.assertEqual(q.sync(self.root, props, "DEMO", NOW), 0)
        actions = sorted(e.action for e in q.entries(self.root, NOW))
        self.assertEqual(actions, ["OPEN_TRACKER_ROW", "REGISTRY_RESET"])
        reload_entry = [e for e in q.entries(self.root, NOW) if e.action == "REGISTRY_RESET"][0]
        self.assertTrue(reload_entry.certain)
        self.assertEqual(reload_entry.env, "DEMO")

    def test_sync_keeps_the_blockers_of_an_uncertain_reload(self) -> None:
        props = propose(limit_snap())  # no audit stage: not certain
        q.sync(self.root, props, "STG", NOW)
        e = [x for x in q.entries(self.root, NOW) if x.action == "REGISTRY_RESET"][0]
        self.assertFalse(e.certain)
        self.assertEqual(e.blockers, ["file complete in the audit"])

    def test_broken_lines_are_skipped(self) -> None:
        pid = self.make()
        with open(str(q.queue_path(self.root)), "a", encoding="utf-8") as fh:
            fh.write("not json\n[1, 2]\n" + '{"ev": "proposed", "id": "x"}\n')
        self.assertEqual([e.id for e in q.entries(self.root, NOW)], [pid])


if __name__ == "__main__":
    unittest.main()
