"""Tests for the shared page style and the wording on the report pages. All data here is made up."""

import sys
import unittest
from datetime import date, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import replay_mornings, run_operator, write_reports  # noqa: E402
from watch import operator, pages  # noqa: E402
from watch.checker import ANOMALY, FAIL, PASS, Finding, Verdict  # noqa: E402
from watch.providers import TemplateWriter  # noqa: E402
from watch.reporter import write_report  # noqa: E402
from watch.report import build_payload  # noqa: E402
from watch.scenarios import scenarios  # noqa: E402


def verdict(v: str, hh: int, mm: int, arrived: int, ready=None, found=None) -> Verdict:  # type: ignore[no-untyped-def]
    return Verdict(date(2026, 11, 6), time(hh, mm), v, 113, arrived, ready, 7, found or [])


class PageStyleTest(unittest.TestCase):
    def test_text_is_escaped_and_raw_is_trusted(self) -> None:
        self.assertEqual(str(pages.esc("<b>&")), "&lt;b&gt;&amp;")
        self.assertEqual(str(pages.esc(pages.Raw("<b>"))), "<b>")
        self.assertNotIn("<script", str(pages.table(["h"], [["<script>x</script>"]])))

    def test_every_verdict_and_finding_code_has_plain_words(self) -> None:
        for v in ("PASS", "WAIT", "ANOMALY", "FAIL"):
            self.assertIn(v, str(pages.verdict_chip(v)))
        playbook = operator.load_playbook()
        for code in playbook["rules"]:
            self.assertNotEqual(pages.code_meaning(code), "", code)

    def test_nice_day_and_nav(self) -> None:
        self.assertEqual(pages.nice_day("2026-11-05"), "Thu 5 Nov 2026")
        self.assertEqual(pages.nice_day("not a date"), "not a date")
        html = pages.page("T", "lead", "", "scorecard")
        self.assertEqual(html.count("aria-current=page>"), 1)
        self.assertIn("viewport", html)
        self.assertNotIn("<script", html)
        self.assertNotIn("http://", html.replace("http://www.w3.org", ""))


class ReplayPageTest(unittest.TestCase):
    def test_numbers_notes_and_gap_are_shown(self) -> None:
        vs = [
            verdict(ANOMALY, 7, 20, 10, found=[Finding("PACE_BEHIND", "WARN", "10 of 113 usual files in at 07:20")]),
            verdict(PASS, 8, 0, 113, ready=time(7, 51)),
        ]
        notes = {
            "source": "handover",
            "days": {"2026-11-06": {"note": "files late", "real_first_load": "08:03", "gate_would_start": "07:52"}},
        }
        page = replay_mornings.render_html({"verdicts": vs, "skipped": ["2026-11-06 12:00"], "data_end": None}, notes)
        for text in (
            "Fri 6 Nov 2026",
            "10 of 113 usual files in",
            "113 of 113 usual files in",
            "Slower than usual",
            "Files late",
            "12 minutes before the real load",
            "07:52",
            "12:00",
        ):
            self.assertIn(text, page)

    def test_note_text_is_escaped(self) -> None:
        notes = {"days": {"2026-11-06": {"note": "<b>x</b>"}}}
        page = replay_mornings.render_html({"verdicts": [verdict(PASS, 8, 0, 113)], "skipped": []}, notes)
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", page)


class OperatorAndReportsPageTest(unittest.TestCase):
    def test_made_up_examples_are_labelled_and_nothing_is_carried_out(self) -> None:
        pb = operator.load_playbook()
        props = []
        for v in scenarios():
            props += operator.propose(v, pb, start_no=len(props) + 1)
        page = run_operator.render_html(
            props, {1: "approved"}, [("attack", True)], demo={p.no for p in props}, playbook=pb
        )
        self.assertIn("Made-up example", page)
        self.assertIn("actions carried out", page)
        self.assertIn("Approved", page)
        self.assertIn("Waiting for a person", page)
        self.assertIn("1 of 1", page)

    def test_reports_page_labels_demo_and_real_and_shows_fallback(self) -> None:
        vs = scenarios()[:2] + [verdict(FAIL, 8, 0, 100, found=[Finding("MISSING_AT_CUTOFF", "FAIL", "x", ("T1",))])]
        w = TemplateWriter()
        results = {w.name: [write_report(build_payload(v), w, None) for v in vs]}
        card = write_reports.scorecard(results, [w])
        page = write_reports.render_html(vs, results, card, n_demo=2)
        self.assertEqual(page.count("'chip neutral'>Made-up example"), 2)
        self.assertEqual(page.count("Real morning"), 1)
        self.assertIn("3 of 3", page)


if __name__ == "__main__":
    unittest.main()
