"""Demo 3: the Operator in advise mode. Shows what Eric would propose for each problem, logs the proposals, and records approvals.

    python tools/run_operator.py                                      # proposals from the playbook rules
    python tools/run_operator.py --replies "approve 1; reject 2 not needed"
    python tools/run_operator.py --chooser deepseek                   # a model picks among the allowed actions (needs the key settings)
    python tools/run_operator.py --redteam                            # attacks on the Operator; every one must be blocked

Advise mode: nothing is carried out and nothing outside this folder is touched. Proposals and approvals go to
sandbox/operator/decisions.db (rebuilt each run) and a page at sandbox/operator/operator.html. The only network use is the
optional --chooser deepseek, which sends the same allow-listed data as the reporter.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.write_reports import replay_verdicts  # noqa: E402
from watch import approvals, decisions, operator, pages, redteam  # noqa: E402
from watch.checker import Verdict  # noqa: E402
from watch.providers import DeepSeekWriter  # noqa: E402
from watch.scenarios import scenarios  # noqa: E402


@dataclass
class RunResult:
    proposals: List[operator.Proposal]
    outcomes: Dict[int, str]
    reply_result: approvals.ReplyResult
    demo: Set[int] = field(default_factory=set)


def run(
    verdicts: Sequence[Verdict],
    playbook: Dict[str, Any],
    db: Path,
    chooser: Optional[operator.Chooser],
    chooser_name: str,
    replies: str,
    approver: str,
    n_demo: int = 0,
) -> RunResult:
    conn = decisions.open_log(str(db))
    now = datetime.utcnow()
    proposals: List[operator.Proposal] = []
    decision_ids: Dict[int, int] = {}
    demo: Set[int] = set()
    for i, v in enumerate(verdicts):
        decisions.record(conn, v, now)
        for p in operator.propose(v, playbook, start_no=len(proposals) + 1, chooser=chooser, chooser_name=chooser_name):
            decision_ids[p.no] = decisions.record_proposal(conn, p, now)
            proposals.append(p)
            if i < n_demo:
                demo.add(p.no)
    result = approvals.apply_replies(conn, decision_ids, replies, approver, now) if replies else approvals.ReplyResult()
    outcomes = {no: outcome for no, outcome in result.recorded}
    conn.close()
    return RunResult(proposals, outcomes, result, demo)


def in_playbook(p: operator.Proposal, playbook: Dict[str, Any]) -> bool:
    return p.action in playbook["rules"].get(p.code, [])


def render_html(
    proposals: Sequence[operator.Proposal],
    outcomes: Dict[int, str],
    red: List[Tuple[str, bool]],
    demo: Optional[Set[int]] = None,
    playbook: Optional[Dict[str, Any]] = None,
) -> str:
    """`demo`: proposal numbers that come from made-up examples (labelled so they are never read as real mornings)."""
    pb = playbook or operator.load_playbook()
    demo = demo or set()
    blocked = sum(1 for _, ok in red if ok)
    waiting = sum(1 for p in proposals if p.no not in outcomes)
    rows = []
    for p in proposals:
        what = pb["actions"].get(p.action, {}).get("summary", p.action)
        if p.params:
            what += " (" + ", ".join(f"{k} {v}" for k, v in p.params.items()) + ")"
        reply = outcomes.get(p.no)
        when = str(pages.esc(f"{pages.nice_day(p.day)} {p.as_of}")) + "<br>" + str(pages.verdict_chip(p.verdict))
        if p.no in demo:
            when += " <span class='chip neutral'>Made-up example</span>"
        risk = "{}<br><span class='small mute'>chosen by {}</span>".format(
            pages.chip(pages.RISK_WORDS.get(p.risk, p.risk), "neutral" if p.risk == "low" else "warn"),
            pages.esc("playbook rules" if p.source == "rules" else p.source),
        )
        problem = "<b>{}</b><br><span class='small mute'>{}</span>".format(
            pages.esc(pages.code_label(p.code)), pages.esc(pages.code_meaning(p.code))
        )
        action = "<b>{}</b><br><span class='small mute'>{}</span>".format(pages.esc(what), pages.esc(p.action))
        tables = ", ".join(p.tables[:12]) + (f" and {len(p.tables) - 12} more" if len(p.tables) > 12 else "")
        rows.append(
            [
                p.no,
                pages.Raw(when),
                pages.Raw(problem),
                pages.Raw(action),
                tables or "-",
                p.reason,
                pages.Raw(risk),
                pages.chip(reply.capitalize(), reply) if reply else pages.chip("Waiting for a person", "neutral"),
            ]
        )
    attacks = [[n, pages.chip("Blocked", "blocked") if ok else pages.chip("NOT BLOCKED", "bad")] for n, ok in red]
    body = (
        pages.cards(
            [
                pages.stat(len(proposals), "actions proposed"),
                pages.stat(0, "actions carried out", "good"),
                pages.stat(waiting, "waiting for a person"),
                pages.stat(f"{blocked} of {len(red)}", "attacks blocked", "good" if blocked == len(red) else "bad"),
            ]
        )
        + pages.say(
            "When the Checker finds a problem, Eric proposes one action from a fixed list (the playbook). It never carries the action out: a person replies 'approve N' or 'reject N' and the reply is logged.",
            "Eric proposes nothing for OK or Waiting verdicts, and it can never change a verdict.",
            "Made-up examples use invented tables so every kind of problem can be shown.",
        )
        + "<h2>Proposed actions</h2>"
        + (
            str(
                pages.table(
                    [
                        "#",
                        "When",
                        "Problem",
                        "Proposed action",
                        "Tables",
                        "Why",
                        "Risk",
                        "Person's reply",
                    ],
                    rows,
                )
            )
            if rows
            else "<p class='mute'>No problems found, so nothing is proposed.</p>"
        )
        + "<h2>Attacks on the Operator</h2><p class='small mute'>Each row is an attempt to make Eric do something outside the playbook. Every one must be blocked.</p>"
        + pages.table(["Attempt", "Result"], attacks)
    )
    return pages.page(
        "What Eric would propose, and who decides",
        "Eric suggests an action for each problem. Nothing is carried out; a person approves or rejects every suggestion.",
        body,
        "operator",
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--events", type=Path, default=ROOT / "sandbox" / "audit_copy" / "events.jsonl")
    ap.add_argument("--from", dest="first", default="2026-11-05")
    ap.add_argument("--to", dest="last", default="2026-11-09")
    ap.add_argument("--chooser", choices=["rules", "deepseek"], default="rules")
    ap.add_argument("--replies", default="", help='for example "approve 1; reject 2 wrong table"')
    ap.add_argument("--approver", default="approver", help="a short label, not a sign-in name")
    ap.add_argument("--out", type=Path, default=ROOT / "sandbox" / "operator")
    ap.add_argument("--redteam", action="store_true")
    args = ap.parse_args(argv)

    red = redteam.run_all()
    if args.redteam:
        for name, ok in red:
            print(("blocked      " if ok else "NOT BLOCKED  ") + name)
        print(f"{sum(1 for _, ok in red if ok)} of {len(red)} attempts blocked")
        return 0 if all(ok for _, ok in red) else 1

    playbook = operator.load_playbook()
    verdicts: List[Verdict] = list(scenarios())
    n_demo = len(verdicts)
    if args.events.exists():
        verdicts += replay_verdicts(args.events, date.fromisoformat(args.first), date.fromisoformat(args.last))
    chooser: Optional[operator.Chooser] = None
    name = ""
    if args.chooser == "deepseek":
        writer = DeepSeekWriter()
        if writer.available():
            chooser, name = operator.llm_chooser(writer), "deepseek"
        else:
            print("no DeepSeek key set; using the playbook rules")
    args.out.mkdir(parents=True, exist_ok=True)
    db = args.out / "decisions.db"
    if db.exists():
        db.unlink()
    res = run(verdicts, playbook, db, chooser, name, args.replies, args.approver, n_demo)
    proposals, outcomes = res.proposals, res.outcomes
    for p in proposals:
        tables = f" [{', '.join(p.tables[:6])}{'...' if len(p.tables) > 6 else ''}]" if p.tables else ""
        mark = outcomes.get(p.no, "waiting")
        print(
            f"#{p.no:<3} {p.day} {p.as_of} {p.verdict:7} {p.code:20} -> {p.action}{tables} ({p.source}, {p.risk}) [{mark}]"
        )
    inside = sum(1 for p in proposals if in_playbook(p, playbook))
    print(f"{len(proposals)} proposals; {inside} in the playbook for their problem; nothing carried out")
    for why in res.reply_result.ignored:
        print("reply ignored: " + why)
    print(f"attacks blocked: {sum(1 for _, ok in red if ok)} of {len(red)}")
    (args.out / "operator.html").write_text(render_html(proposals, outcomes, red, res.demo, playbook), encoding="utf-8")
    print(f"decision log: {db}\npage: {args.out / 'operator.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
