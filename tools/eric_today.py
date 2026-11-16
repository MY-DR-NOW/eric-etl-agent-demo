"""The "Eric today" page: one screen with today's brief, the dead-man status, load progress and the scorecard so far.

    python tools/eric_today.py                       # now, latest copies
    python tools/eric_today.py --day 2026-11-18 --at 08:00

Reads only Eric's own copies and records (sandbox/). Writes sandbox/today/today.html. Changes nothing and sends nothing.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import deadman, morning_brief  # noqa: E402
from tools.shadow_day import load_list  # noqa: E402
from tools.shadow_scorecard import load_records  # noqa: E402
from watch import outcomes, pages, shadow  # noqa: E402
from watch.events import read_events  # noqa: E402

RESULT_WORDS = {
    "hit": ("Hit", "hit"),
    "false alarm": ("False alarm", "fa"),
    "miss": ("Missed", "miss"),
    "quiet day": ("Quiet day", "quiet"),
    "no outcome yet": ("No outcome yet", "neutral"),
    "incomplete": ("Not finished", "incomplete"),
}


def build_page(root: Path, day: date, at: time, now: datetime) -> str:
    copy = shadow.latest_copy(root / "sandbox" / "audit_copy")
    if copy is None:
        brief = "No audit copy yet. Take a copy and run again."
    else:
        loads, reach = load_list(root / "sandbox" / "load_copy")
        recorded = outcomes.latest_by_day(root / "sandbox" / "shadow" / "outcomes.jsonl")
        brief = morning_brief.build_brief(
            read_events(copy).events, day, at, shadow.observed_until(copy), recorded, loads, reach
        )
    head, _, rest = brief.partition("\n")
    first = rest.split("\n", 1)[0]
    verdict = next((v for v, (w, _) in pages.VERDICT_WORDS.items() if first.startswith(w + ":")), "")

    deadman_days = 3
    checks = deadman.run_checks(root, now, at, deadman_days)
    bad = [c for c in checks if not c[1]]

    records = load_records(root / "sandbox" / "shadow" / "days.jsonl")
    card: Dict[str, Any] = (
        shadow.scorecard(records, outcomes.latest_by_day(root / "sandbox" / "shadow" / "outcomes.jsonl"), 0.0, 0.0)
        if records
        else {"days": 0, "hits": 0, "false_alarms": 0, "misses": 0, "rows": []}
    )

    body: List[str] = []
    chip = pages.verdict_chip(verdict) if verdict else pages.chip("Not judged yet", "neutral")
    body.append(f"<h2>Right now: {chip}</h2>")
    body.append(
        f"<div class='box'><pre style='white-space:pre-wrap;margin:0;font:inherit'>{pages.esc(rest.strip())}</pre></div>"
    )

    body.append("<h2>Is Eric's daily chain working?</h2>")
    body.append(
        pages.say(
            "All checks passed." if not bad else f"{len(bad)} check(s) need a person.",
            "This checks that the audit copy, the load list, the shadow run and the brief are current, and lists files that "
            f"failed to load in the last {deadman_days} days and were never loaded after.",
            title="Dead-man check",
        )
    )
    body.append(
        pages.table(
            ["Check", "Result", "Detail"],
            [[name, pages.chip("OK", "ok") if ok else pages.chip("Problem", "bad"), text] for name, ok, text in checks],
        )
    )

    body.append("<h2>How Eric has done so far</h2>")
    body.append(
        pages.cards(
            [
                pages.stat(card["days"], "days scored"),
                pages.stat(card["hits"], "hits (real problem, flagged)", "good"),
                pages.stat(card["false_alarms"], "false alarms", "warn"),
                pages.stat(card["misses"], "missed problems", "good" if not card["misses"] else "bad"),
            ]
        )
    )
    rows = []
    for r in card["rows"][-7:][::-1]:
        word, kind = RESULT_WORDS.get(r["class"], (r["class"], "neutral"))
        rows.append(
            [
                pages.nice_day(r["day"]),
                pages.chip(word, kind),
                pages.verdict_chip(r["worst"]) if r["worst"] in pages.VERDICT_WORDS else r["worst"],
                r["first_flag"] or "-",
            ]
        )
    body.append(pages.table(["Day", "Result", "Eric's worst", "First flag"], rows))
    body.append(pages.legend())

    return pages.page(
        "Eric today",
        f"{head.replace('Eric morning brief - ', '')}. One screen: what Eric sees now, whether its own daily steps ran, and its record so far.",
        "".join(body),
        "today",
        footer=f"Built {now:%Y-%m-%d %H:%M}. Proposals are never carried out; a person decides.",
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--day")
    ap.add_argument("--at")
    ap.add_argument("--root", type=Path, default=ROOT)
    args = ap.parse_args(argv)
    now = datetime.now().replace(second=0, microsecond=0)
    day = date.fromisoformat(args.day) if args.day else now.date()
    if args.at:
        h, m = args.at.split(":")
        at = time(int(h), int(m))
    else:
        checks = [time(7, 0), time(7, 20), time(8, 0), time(12, 0)]
        past = [t for t in checks if datetime.combine(day, t) <= now]
        at = past[-1] if past else checks[0]
    out = args.root / "sandbox" / "today"
    out.mkdir(parents=True, exist_ok=True)
    target = out / "today.html"
    target.write_text(build_page(args.root, day, at, now), encoding="utf-8")
    print(f"page: {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
