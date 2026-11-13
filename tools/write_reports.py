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
import json
import sys
from collections import Counter
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.replay_mornings import POLL_MINUTES  # noqa: E402
from watch import pages  # noqa: E402
from watch.shadow import covered_until, observed_until  # noqa: E402
from watch.checker import Verdict, evaluate, group_by_day, rules_for  # noqa: E402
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
    data_end = covered_until(read.events, observed_until(events))
    out: List[Verdict] = []
    d = first
    while d <= last:
        for t in AS_OF:
            if (
                d in days
                and data_end is not None
                and datetime.combine(d, t) <= data_end + timedelta(minutes=POLL_MINUTES)
            ):
                waived, cutoff = rules_for(d)
                out.append(evaluate(days, d, t, waived=waived, cutoff=cutoff))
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


def render_html(
    verdicts: Sequence[Verdict],
    results: Dict[str, List[ReportResult]],
    card: List[Dict[str, Any]],
    n_demo: int = 0,
) -> str:
    """`n_demo`: how many of the first verdicts are made-up examples (shown labelled, never as real mornings)."""
    ran = [r for r in card if r.get("status") == "ran"]
    stat_cards = [pages.stat(len(verdicts), "verdicts written up"), pages.stat(len(results), "writers")]
    if ran:
        total = sum(r["reports"] for r in ran)
        own = sum(int(str(r["own_pass_rate"]).split("/")[0]) for r in ran)
        stat_cards.append(
            pages.stat(f"{own} of {total}", "passed the rules on their own", "good" if own == total else "warn")
        )
        stat_cards.append(pages.stat(sum(r["invented_facts"] for r in ran), "invented facts", "good"))
    writer_rows = []
    for r in card:
        if r.get("status") != "ran":
            writer_rows.append(
                [r["writer"], pages.chip("Skipped", "neutral", "No key set for this writer"), "-", "-", "-", "-", "-"]
            )
            continue
        fell = f", {r['fell_back']} replaced by the template" if r["fell_back"] else ""
        writer_rows.append(
            [
                r["writer"],
                pages.chip("Ran", "ok"),
                f"{r['own_pass_rate']} passed on its own" + fell,
                r["invented_facts"],
                r["avg_words"],
                f"{r['avg_seconds']} s",
                f"{r['tokens_in']} in / {r['tokens_out']} out" if r["tokens_in"] or r["tokens_out"] else "-",
            ]
        )
    blocks: List[str] = []
    for i, v in enumerate(verdicts):
        cols = ""
        for name, rs in results.items():
            res = rs[i]
            if res.fell_back:
                why = ", ".join(res.problems + ([res.error] if res.error else []))
                status = str(pages.chip("Replaced by template", "warn", why))
                extra = "<div class='small mute'>Why: {}. Its own text was: {}</div>".format(
                    pages.esc(why), pages.esc(res.raw_text)
                )
            else:
                status, extra = str(pages.chip("Passed the rules", "ok")), ""
            cols += "<div class='col'><div class='who'>{who}</div>{text}<div>{status}</div>{extra}</div>".format(
                who=pages.esc(name), text=pages.esc(res.text), status=status, extra=extra
            )
        label = "Made-up example" if i < n_demo else "Real morning"
        facts = f"{v.arrived} of {v.expected} usual files in"
        if v.codes():
            facts += "; " + ", ".join(pages.code_label(c) for c in v.codes())
        blocks.append(
            "<section class='day'><header><h3>{when}</h3><span>{chip} <span class='chip neutral'>{label}</span></span></header>"
            "<p class='small mute'>Checker facts: {facts}</p><div class='cols'>{cols}</div></section>".format(
                when=pages.esc(f"{pages.nice_day(v.day.isoformat())} at {v.as_of:%H:%M}"),
                chip=pages.verdict_chip(v.verdict),
                label=pages.esc(label),
                facts=pages.esc(facts),
                cols=cols,
            )
        )
    body = (
        pages.cards(stat_cards)
        + pages.say(
            "The verdict (OK, Waiting, Look, Problem) always comes from the Checker's rules. A writer only turns it into plain words for people.",
            "Every report is checked by simple rules: it must state the verdict and what to do, it may not mention files or numbers that are not in the data, and it may not say things are fine on a Look or Problem verdict. A report that fails is replaced by the template.",
            "Made-up examples use invented table names and exist only to show every kind of verdict.",
        )
        + "<h2>How each writer did</h2>"
        + pages.table(
            ["Writer", "Status", "Result", "Invented facts", "Average words", "Average time", "Tokens"], writer_rows
        )
        + "<h2>The same verdicts, written by each writer</h2>"
        + "".join(blocks)
    )
    return pages.page(
        "Eric's written reports",
        "The same verdicts written up in plain words by each available writer, with the rule check shown next to each.",
        body,
        "reports",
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
    n_demo = len(verdicts)
    if args.events.exists():
        verdicts += replay_verdicts(args.events, date.fromisoformat(args.first), date.fromisoformat(args.last))
    writers = make_writers([x.strip() for x in args.writers.split(",") if x.strip()])
    args.out.mkdir(parents=True, exist_ok=True)
    log = args.out / "payloads.jsonl"
    if log.exists():
        log.unlink()
    results = run(verdicts, [w for w in writers], log)
    card = scorecard(results, writers)
    (args.out / "reports.html").write_text(render_html(verdicts, results, card, n_demo), encoding="utf-8")
    for row in card:
        print(json.dumps(row))
    sent = sum(1 for _ in open(str(log), encoding="utf-8")) if log.exists() else 0
    print(f"{len(verdicts)} verdicts; {sent} prompt(s) sent out (logged in {log})")
    print(f"page: {args.out / 'reports.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
