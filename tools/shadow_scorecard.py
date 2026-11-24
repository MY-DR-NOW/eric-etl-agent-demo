"""Scorecard for shadow mode: Eric's verdicts against what really happened. Prints counts and writes an evidence page.

    python tools/shadow_scorecard.py
    python tools/shadow_scorecard.py --price-in 0.30 --price-out 1.20      # price per million tokens, to show cost per day

Reads sandbox/shadow/days.jsonl (from tools/shadow_day.py) and sandbox/shadow/outcomes.jsonl (from tools/record_outcome.py).
Writes sandbox/shadow/scorecard.html. Definitions are on the page.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from watch import outcomes, pages, shadow  # noqa: E402


def load_deadman(path: Path) -> Dict[str, List[str]]:
    """Day -> names of dead-man checks that had a PROBLEM at any run that day (sandbox/deadman/history.jsonl)."""
    out: Dict[str, List[str]] = {}
    if not path.exists():
        return out
    for raw in path.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(raw)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get("problems"):
            names = out.setdefault(str(e.get("day")), [])
            names += [str(n) for n in e["problems"] if str(n) not in names]
    return out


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


_KIND = {
    "hit": ("hit", "Eric flagged it and something really was wrong."),
    "false alarm": ("fa", "Eric flagged it but nothing was really wrong."),
    "miss": ("miss", "Eric did not flag it but something really was wrong."),
    "quiet day": ("quiet", "No flag and nothing wrong."),
    "incomplete": ("incomplete", "The event copy did not cover every check time yet. Not scored."),
    "no outcome yet": ("neutral", "Waiting for a person to record what really happened."),
}
_LABEL = {
    "hit": "Hit",
    "false alarm": "False alarm",
    "miss": "Missed",
    "quiet day": "Quiet day",
    "incomplete": "Not finished",
    "no outcome yet": "Needs outcome",
}


def _mins(v: Any) -> str:
    return "-" if v is None else f"{v:+d} min" if isinstance(v, int) else str(v)


def render_html(card: Dict[str, Any]) -> str:
    counts: Dict[str, int] = card["counts"]
    scored = sum(counts.get(k, 0) for k in ("hit", "false alarm", "miss", "quiet day"))
    flagged = counts.get("hit", 0) + counts.get("false alarm", 0)
    parts: List[str] = []
    if scored:
        parts.append(
            f"Of {scored} scored day(s), Eric raised a flag on {flagged}. {counts.get('hit', 0)} were real problems and "
            f"{counts.get('false alarm', 0)} were false alarms ({card['weekday_false_alarms']} of them on weekdays). "
            f"It missed {card['misses']} real problem(s)."
        )
    else:
        parts.append(
            "No day is fully scored yet. A day is scored once the event copy covers every check time and a person has recorded what really happened."
        )
    if card.get("deadman_gap_days"):
        parts.append(
            f"{card['deadman_gap_days']} day(s) were judged while the dead-man check had a problem (see the Dead-man column). "
            "Those days are scored as they stand: whether they count toward the 10 days is a decision for the owners."
        )
    waiting = counts.get("no outcome yet", 0)
    unfinished = counts.get("incomplete", 0)
    if waiting or unfinished:
        parts.append(
            f"{waiting} day(s) are waiting for an outcome and {unfinished} day(s) are not finished, so they are not counted above."
        )
    parts.append(
        "A few days is not enough to judge Eric. This page shows how it compares so far; it does not prove it is reliable."
    )
    rows = []
    for r in card["rows"]:
        kind, meaning = _KIND[r["class"]]
        rows.append(
            [
                pages.nice_day(r["day"]) + (" (weekend)" if r["weekend"] else ""),
                pages.chip(_LABEL[r["class"]], kind, meaning),
                pages.verdict_chip(r["worst"]) if r["worst"] in pages.VERDICT_WORDS else r["worst"],
                r["first_flag"] or "-",
                _mins(r["lead_minutes"]),
                "-" if r["avoidable_wait_minutes"] is None else f"{r['avoidable_wait_minutes']} min",
                "-" if r["touches"] is None else r["touches"],
                ", ".join(r["deadman_problems"]) or "-",
                r["note"],
            ]
        )
    week_rows = [
        [
            k,
            v.get("days", 0),
            v.get("hit", 0),
            v.get("false alarm", 0),
            v.get("miss", 0),
            v.get("quiet day", 0),
            v.get("incomplete", 0) + v.get("no outcome yet", 0),
            v.get("touches", 0),
        ]
        for k, v in card["weeks"].items()
    ]
    writer_rows = [
        [
            w,
            c["reports"],
            "-" if c["grader_pass_rate"] is None else f"{round(100 * c['grader_pass_rate'])}%",
            c["tokens_in"],
            c["tokens_out"],
            f"{c['cost_per_day']:.4f}" if card.get("priced") else "price not set",
        ]
        for w, c in card["writers"].items()
    ]
    lead = card["lead_minutes_median"]
    body = (
        pages.cards(
            [
                pages.stat(scored, "days scored"),
                pages.stat(counts.get("hit", 0), "hits (real problem, flagged)", "good"),
                pages.stat(counts.get("false alarm", 0), "false alarms", "warn"),
                pages.stat(card["misses"], "missed problems", "bad" if card["misses"] else "good"),
                pages.stat(
                    "-" if lead is None else f"{lead:g} min",
                    f"median head start ({len(card['lead_minutes_all'])} day(s) with a notice time)",
                ),
                pages.stat(card["human_touches"], "human touches"),
                pages.stat(card["proposals"], "actions proposed, none carried out"),
            ]
        )
        + pages.say(*parts)
        + "<h2>Day by day</h2>"
        + pages.table(
            [
                "Day",
                "Result",
                "Eric's worst",
                "First flag",
                "Head start",
                "Avoidable wait",
                "Human touches",
                "Dead-man",
                "What happened",
            ],
            rows,
        )
        + "<p class='small mute'>Head start = minutes from Eric's first flag to when a person or the audit first noticed (+ means Eric was earlier). "
        "Avoidable wait = minutes from Eric saying every usual file is in to the real first load. A dash means that time was not recorded.</p>"
        + "<h2>Week by week</h2>"
        + pages.table(
            ["Week", "Days", "Hits", "False alarms", "Missed", "Quiet", "Not counted", "Human touches"], week_rows
        )
        + "<h2>Report writers</h2>"
        + (
            str(
                pages.table(
                    ["Writer", "Reports", "Passed rules on its own", "Tokens in", "Tokens out", "Cost per day"],
                    writer_rows,
                )
            )
            if writer_rows
            else "<p class='mute'>No writer has run in shadow mode yet.</p>"
        )
        + str(
            pages.details(
                "How days are scored",
                "<ul class='why'>"
                "<li><b>Flag:</b> Eric's verdict was Look or Problem at any check time (07:00, 07:20, 08:00, 12:00).</li>"
                "<li><b>Hit:</b> flagged, and a person says something was really wrong. <b>False alarm:</b> flagged, nothing wrong. "
                "<b>Missed:</b> not flagged, something was wrong. <b>Quiet day:</b> neither.</li>"
                "<li><b>Not finished:</b> the event copy did not cover every check time, so the day is not scored yet. It finishes once a later copy covers it.</li>"
                "<li><b>Weekends</b> use the same 08:00 cutoff as the morning gate, so a late weekend morning counts as a flag.</li></ul>",
            )
        )
    )
    return pages.page(
        "How Eric compares with real mornings",
        "Each day Eric reads the file audit and gives verdicts. A person then records what really happened. This page compares the two.",
        body,
        "scorecard",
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
    card = shadow.scorecard(
        records,
        outcomes.latest_by_day(args.dir / "outcomes.jsonl"),
        args.price_in,
        args.price_out,
        load_deadman(args.dir.parent / "deadman" / "history.jsonl"),
    )
    card["priced"] = bool(args.price_in or args.price_out)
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
