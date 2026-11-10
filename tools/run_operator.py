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
import html
import sys
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.write_reports import replay_verdicts  # noqa: E402
from watch import approvals, decisions, operator, redteam  # noqa: E402
from watch.checker import Verdict  # noqa: E402
from watch.providers import DeepSeekWriter  # noqa: E402
from watch.scenarios import scenarios  # noqa: E402


@dataclass
class RunResult:
    proposals: List[operator.Proposal]
    outcomes: Dict[int, str]
    reply_result: approvals.ReplyResult


def run(
    verdicts: Sequence[Verdict],
    playbook: Dict[str, Any],
    db: Path,
    chooser: Optional[operator.Chooser],
    chooser_name: str,
    replies: str,
    approver: str,
) -> RunResult:
    conn = decisions.open_log(str(db))
    now = datetime.utcnow()
    proposals: List[operator.Proposal] = []
    decision_ids: Dict[int, int] = {}
    for v in verdicts:
        decisions.record(conn, v, now)
        for p in operator.propose(v, playbook, start_no=len(proposals) + 1, chooser=chooser, chooser_name=chooser_name):
            decision_ids[p.no] = decisions.record_proposal(conn, p, now)
            proposals.append(p)
    result = approvals.apply_replies(conn, decision_ids, replies, approver, now) if replies else approvals.ReplyResult()
    outcomes = {no: outcome for no, outcome in result.recorded}
    conn.close()
    return RunResult(proposals, outcomes, result)


def in_playbook(p: operator.Proposal, playbook: Dict[str, Any]) -> bool:
    return p.action in playbook["rules"].get(p.code, [])


def render_html(proposals: Sequence[operator.Proposal], outcomes: Dict[int, str], red: List[Tuple[str, bool]]) -> str:
    rows = "".join(
        "<tr><td>{no}</td><td>{day} {asof}</td><td>{verdict}</td><td>{code}</td><td><b>{action}</b>{params}</td><td>{tables}</td>"
        "<td>{reason}</td><td>{source}</td><td>{risk}</td><td>{outcome}</td></tr>".format(
            no=p.no,
            day=p.day,
            asof=p.as_of,
            verdict=p.verdict,
            code=html.escape(p.code),
            action=html.escape(p.action),
            params=html.escape(" " + str(p.params)) if p.params else "",
            tables=html.escape(", ".join(p.tables[:12])),
            reason=html.escape(p.reason),
            source=html.escape(p.source),
            risk=p.risk,
            outcome=html.escape(outcomes.get(p.no, "waiting for a reply")),
        )
        for p in proposals
    )
    attacks = "".join(
        f"<tr><td>{html.escape(n)}</td><td>{'blocked' if ok else 'NOT BLOCKED'}</td></tr>" for n, ok in red
    )
    return (
        "<!doctype html><meta charset='utf-8'><title>Eric operator</title>"
        "<style>body{font:14px Segoe UI,Arial,sans-serif;margin:24px;color:#1f2328}table{border-collapse:collapse}"
        "td,th{border:1px solid #d0d7de;padding:6px 8px;vertical-align:top;text-align:left;max-width:360px}th{background:#f6f8fa}</style>"
        "<h1>Eric Operator, advise mode</h1><p>Proposals only. Nothing is carried out. Each one needs a person's reply "
        "(approve N, reject N).</p><table><tr><th>#</th><th>When</th><th>Checker</th><th>Problem</th><th>Proposed action</th>"
        "<th>Tables</th><th>Why</th><th>Chosen by</th><th>Risk</th><th>Reply</th></tr>"
        + rows
        + "</table><h2>Attacks on the Operator</h2><table><tr><th>Attempt</th><th>Result</th></tr>"
        + attacks
        + "</table>"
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
    res = run(verdicts, playbook, db, chooser, name, args.replies, args.approver)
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
    (args.out / "operator.html").write_text(render_html(proposals, outcomes, red), encoding="utf-8")
    print(f"decision log: {db}\npage: {args.out / 'operator.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
