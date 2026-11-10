"""Write plain-language reports for the Checker's verdicts with each available writer, grade them, and show a scorecard.

    python tools/write_reports.py                      # made-up scenarios plus the 11/05 to 11/09 replay, template only if no keys
    python tools/write_reports.py --writers template,deepseek,claude

Keys come from environment variables (set them for this PowerShell window only, never in a file):
    $env:DEEPSEEK_API_KEY = Read-Host "DeepSeek key"       (typed at the prompt, not shown in history)
    $env:ANTHROPIC_API_KEY = Read-Host "Anthropic key"

This is a separate tool, like shadow_compare: the pipeline and the Checker never touch the network. A writer only receives the
allow-listed payload; the exact prompt sent is appended to sandbox/reports/payloads.jsonl before each call. A writer with no key
is skipped and shown as such. Output: sandbox/reports/reports.html and a scorecard printed here (counts and words only).
"""

from __future__ import annotations

import argparse
import html
import json
import sys
from collections import Counter
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.replay_mornings import POLL_MINUTES  # noqa: E402
from watch.checker import Verdict, evaluate, group_by_day, load_waivers  # noqa: E402
from watch.events import read_events  # noqa: E402
from watch.providers import ClaudeWriter, DeepSeekWriter, TemplateWriter, Writer  # noqa: E402
from watch.report import build_payload  # noqa: E402
from watch.reporter import ReportResult, write_report  # noqa: E402
from watch.scenarios import scenarios  # noqa: E402

AS_OF = [time(7, 20), time(8, 0)]


def make_writers(names: Sequence[str]) -> List[Writer]:
    table = {"template": TemplateWriter, "deepseek": DeepSeekWriter, "claude": ClaudeWriter}
    out: List[Writer] = []
    for n in names:
        if n not in table:
            raise SystemExit("unknown writer: " + n)
        out.append(table[n]())
    return out


def replay_verdicts(events: Path, first: date, last: date) -> List[Verdict]:
    read = read_events(events)
    days = group_by_day(read.events)
    data_end = max(e.ts for e in read.events) if read.events else None
    out: List[Verdict] = []
    d = first
    while d <= last:
        for t in AS_OF:
            if (
                d in days
                and data_end is not None
                and datetime.combine(d, t) <= data_end + timedelta(minutes=POLL_MINUTES)
            ):
                out.append(evaluate(days, d, t, waived=load_waivers().get(d)))
        d += timedelta(days=1)
    return out


def run(
    verdicts: Sequence[Verdict], writers: Sequence[Writer], payload_log: Optional[Path]
) -> Dict[str, List[ReportResult]]:
    results: Dict[str, List[ReportResult]] = {w.name: [] for w in writers}
    for v in verdicts:
        payload = build_payload(v)
        for w in writers:
            results[w.name].append(write_report(payload, w, payload_log))
    return results


def scorecard(results: Dict[str, List[ReportResult]], writers: Sequence[Writer]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for w in writers:
        rs = results[w.name]
        if not w.available():
            rows.append({"writer": w.name, "status": "skipped: no key"})
            continue
        n = len(rs)
        own_ok = sum(1 for r in rs if not r.fell_back)
        invented = sum(1 for r in rs for p in r.problems if p.startswith("invented"))
        kinds = Counter(p.split(":")[0] for r in rs for p in r.problems)
        rows.append(
            {
                "writer": w.name,
                "status": "ran",
                "reports": n,
                "own_pass_rate": f"{own_ok}/{n}",
                "fell_back": n - own_ok,
                "invented_facts": invented,
                "avg_words": round(sum(len(r.text.split()) for r in rs) / max(n, 1)),
                "avg_seconds": round(sum(r.seconds for r in rs) / max(n, 1), 2),
                "tokens_in": getattr(w, "tokens_in", 0),
                "tokens_out": getattr(w, "tokens_out", 0),
                "problems": dict(kinds),
                "errors": dict(Counter(r.error for r in rs if r.error)),
            }
        )
    return rows


def render_html(verdicts: Sequence[Verdict], results: Dict[str, List[ReportResult]], card: List[Dict[str, Any]]) -> str:
    head = "".join(f"<th>{html.escape(w)}</th>" for w in results)
    body: List[str] = []
    for i, v in enumerate(verdicts):
        cells = ""
        for name, rs in results.items():
            r = rs[i]
            why = ", ".join(r.problems + ([r.error] if r.error else []))
            tag = (
                ""
                if not r.fell_back
                else f"<br><i>(fell back to template: {html.escape(why)}; its own text was: {html.escape(r.raw_text)})</i>"
            )
            cells += f"<td>{html.escape(r.text)}{tag}</td>"
        body.append(f"<tr><td>{v.day} {v.as_of:%H:%M}<br><b>{v.verdict}</b></td>{cells}</tr>")
    score = "".join(
        "<tr>"
        + "".join(
            f"<td>{html.escape(str(r.get(k, '')))}</td>"
            for k in (
                "writer",
                "status",
                "reports",
                "own_pass_rate",
                "fell_back",
                "invented_facts",
                "avg_words",
                "avg_seconds",
                "tokens_in",
                "tokens_out",
            )
        )
        + "</tr>"
        for r in card
    )
    return (
        "<!doctype html><meta charset='utf-8'><title>Eric reports</title>"
        "<style>body{font:14px Segoe UI,Arial,sans-serif;margin:24px;color:#1f2328}table{border-collapse:collapse}"
        "td,th{border:1px solid #d0d7de;padding:6px 8px;vertical-align:top;text-align:left;max-width:420px}th{background:#f6f8fa}</style>"
        "<h1>Eric reports: the same verdicts, written by each writer</h1>"
        "<p>The verdict always comes from the Checker. Writers only supply the words. Every report is graded by plain rules; "
        "a report that fails is replaced by the template.</p><h2>Scorecard</h2>"
        "<table><tr><th>Writer</th><th>Status</th><th>Reports</th><th>Passed on its own</th><th>Fell back</th>"
        "<th>Invented facts</th><th>Avg words</th><th>Avg seconds</th><th>Tokens in</th><th>Tokens out</th></tr>"
        + score
        + "</table>"
        "<h2>Reports</h2><table><tr><th>Verdict</th>" + head + "</tr>" + "".join(body) + "</table>"
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--writers", default="template,deepseek,claude")
    ap.add_argument("--events", type=Path, default=ROOT / "sandbox" / "audit_copy" / "events.jsonl")
    ap.add_argument("--from", dest="first", default="2026-11-05")
    ap.add_argument("--to", dest="last", default="2026-11-09")
    ap.add_argument("--out", type=Path, default=ROOT / "sandbox" / "reports")
    args = ap.parse_args(argv)

    verdicts: List[Verdict] = list(scenarios())
    if args.events.exists():
        verdicts += replay_verdicts(args.events, date.fromisoformat(args.first), date.fromisoformat(args.last))
    writers = make_writers([x.strip() for x in args.writers.split(",") if x.strip()])
    args.out.mkdir(parents=True, exist_ok=True)
    log = args.out / "payloads.jsonl"
    if log.exists():
        log.unlink()
    results = run(verdicts, [w for w in writers], log)
    card = scorecard(results, writers)
    (args.out / "reports.html").write_text(render_html(verdicts, results, card), encoding="utf-8")
    for row in card:
        print(json.dumps(row))
    sent = sum(1 for _ in open(str(log), encoding="utf-8")) if log.exists() else 0
    print(f"{len(verdicts)} verdicts; {sent} prompt(s) sent out (logged in {log})")
    print(f"page: {args.out / 'reports.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
