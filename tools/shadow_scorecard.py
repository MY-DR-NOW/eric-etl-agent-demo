"""Scorecard for shadow mode: Eric's verdicts against what really happened. Prints counts and writes an evidence page.

    python tools/shadow_scorecard.py
    python tools/shadow_scorecard.py --price-in 0.30 --price-out 1.20      # price per million tokens, to show cost per day

Reads sandbox/shadow/days.jsonl (from tools/shadow_day.py) and sandbox/shadow/outcomes.jsonl (from tools/record_outcome.py).
Writes sandbox/shadow/scorecard.html. Definitions are on the page.
"""

from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from watch import outcomes, shadow  # noqa: E402


def load_records(path: Path) -> Dict[str, Dict[str, Any]]:
    """Latest record per day (later lines replace earlier ones; earlier ones stay in the file as history)."""
    out: Dict[str, Dict[str, Any]] = {}
    if not path.exists():
        return out
    with open(str(path), encoding="utf-8") as fh:
        for raw in fh:
            if raw.strip():
                rec = json.loads(raw)
                out[rec["day"]] = rec
    return out


def render_html(card: Dict[str, Any]) -> str:
    def cell(v: Any) -> str:
        return html.escape("" if v is None else str(v))

    rows = "".join(
        "<tr>"
        + "".join(
            f"<td>{cell(r[k])}</td>"
            for k in (
                "day",
                "class",
                "worst",
                "first_flag",
                "lead_minutes",
                "avoidable_wait_minutes",
                "touches",
                "proposals",
                "note",
            )
        )
        + "</tr>"
        for r in card["rows"]
    )
    totals = (
        f"<p>{card['days']} day(s): {card['hits']} hit(s), {card['false_alarms']} false alarm(s) "
        f"({card['weekday_false_alarms']} on weekdays), {card['misses']} miss(es). Median lead time: "
        f"{cell(card['lead_minutes_median'])} min. Avoidable wait total: {card['avoidable_wait_minutes_total']} min. "
        f"Human touches: {card['human_touches']}. Proposals logged: {card['proposals']} (none carried out).</p>"
    )
    writers = "".join(
        f"<tr><td>{cell(w)}</td><td>{c['reports']}</td><td>{cell(None if c['grader_pass_rate'] is None else round(c['grader_pass_rate'], 3))}</td>"
        f"<td>{c['tokens_in']}</td><td>{c['tokens_out']}</td><td>{round(c['cost_per_day'], 4)}</td></tr>"
        for w, c in card["writers"].items()
    )
    weeks = "".join(f"<tr><td>{cell(k)}</td><td>{cell(json.dumps(v))}</td></tr>" for k, v in card["weeks"].items())
    return (
        "<!doctype html><meta charset='utf-8'><title>Eric shadow scorecard</title>"
        "<style>body{font:14px Segoe UI,Arial,sans-serif;margin:24px;color:#1f2328}table{border-collapse:collapse}"
        "td,th{border:1px solid #d0d7de;padding:6px 8px;text-align:left}th{background:#f6f8fa}</style>"
        "<h1>Eric shadow scorecard</h1>"
        + totals
        + "<h2>By day</h2><table><tr><th>Day</th><th>Result</th><th>Eric's worst</th>"
        "<th>First flag</th><th>Lead (min)</th><th>Avoidable wait (min)</th><th>Touches</th><th>Proposals</th><th>Note</th></tr>"
        + rows
        + "</table><h2>By week</h2><table><tr><th>Week</th><th>Counts</th></tr>"
        + weeks
        + "</table><h2>Writers</h2><table><tr><th>Writer</th><th>Reports</th><th>Grader pass rate</th><th>Tokens in</th>"
        "<th>Tokens out</th><th>Cost per day</th></tr>" + writers + "</table>"
        "<h2>Definitions</h2><ul>"
        "<li>Alarm: Eric's verdict was FAIL or ANOMALY at any check time that day.</li>"
        "<li>Hit: alarm and a person says something was really wrong. False alarm: alarm and nothing was wrong. "
        "Miss: no alarm and something was wrong. Quiet day: no alarm and nothing was wrong.</li>"
        "<li>Lead time: minutes from Eric's first flag to the first time a person or the audit noticed (positive means Eric was earlier).</li>"
        "<li>Avoidable wait: minutes between Eric saying every usual file is in and the real first load.</li>"
        "<li>Incomplete: the event copy did not cover every check time, so the day is not scored.</li>"
        "<li>Weekends use the same 08:00 cutoff as the morning gate, so a late weekend morning counts as an alarm.</li></ul>"
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", type=Path, default=ROOT / "sandbox" / "shadow")
    ap.add_argument("--price-in", type=float, default=0.0, help="per million input tokens")
    ap.add_argument("--price-out", type=float, default=0.0, help="per million output tokens")
    args = ap.parse_args(argv)
    records = load_records(args.dir / "days.jsonl")
    if not records:
        print("no shadow days yet; run tools/shadow_day.py")
        return 2
    card = shadow.scorecard(records, outcomes.latest_by_day(args.dir / "outcomes.jsonl"), args.price_in, args.price_out)
    for r in card["rows"]:
        print(
            f"{r['day']} {r['class']:15} worst={r['worst']:8} first_flag={r['first_flag'] or '-':6} lead={r['lead_minutes']} touches={r['touches']}"
        )
    print(
        f"{card['days']} days; hits {card['hits']}, false alarms {card['false_alarms']}, misses {card['misses']}; "
        f"median lead {card['lead_minutes_median']} min; touches {card['human_touches']}; proposals {card['proposals']}"
    )
    (args.dir / "scorecard.html").write_text(render_html(card), encoding="utf-8")
    print(f"page: {args.dir / 'scorecard.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
