"""The static team page: ERIC's latest check and five fixed questions, written by tools/pulse.py with --publish-feed.

    python tools/team_page.py [--root <folder>] [--feed <folder>] [--out <file>]   # write team.html for a folder (default: this repo)

No model, no login, no outside request. Each answer comes from the same check as the Control Room and shows its facts, source
and time (MST), or "not known". Nothing is typed by the reader, so there is no question box on this page.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import web  # noqa: E402
from watch import ask  # noqa: E402

CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'"
STYLE = """
body{font-family:Segoe UI,Arial,sans-serif;margin:20px 26px;color:#1f2328;background:#f6f8fa;max-width:960px}
h1{margin:0 0 6px;font-size:26px} h2{font-size:16px;margin:0 0 6px}
.badge{color:#fff;font-weight:700;border-radius:12px;padding:8px 16px;display:inline-block;margin:6px 0 12px}
.card{background:#fff;border-radius:8px;padding:12px 14px;margin:10px 0;box-shadow:0 1px 3px rgba(0,0,0,.1)}
.sub{color:#57606a;font-size:13px} .answer{border-left:6px solid #2b6cb0}
"""


def load(root: Path, feed: Optional[Path] = None) -> Optional[ask.Context]:
    return web.load_context(root, feed)


def page(ctx: Optional[ask.Context]) -> str:
    e = web._e
    if ctx is None:
        body = '<div class="card">No check yet. ERIC has not written a check in this folder.</div>'
        head = ""
    else:
        worst = max(ctx.status.values(), key=lambda s: ask._RANK.get(s, 1)) if ctx.status else "UNKNOWN"
        head = (
            f'<span class="badge" style="background:{web.COLORS.get(worst, "#6b7280")}">'
            f"Overall: {e(web.WORDS.get(worst, worst))} &middot; {len(ctx.alerts)} open</span>"
        )
        items = "".join(f"<li><b>{e(a.get('level'))}</b> {e(a.get('title'))}</li>" for a in ctx.alerts)
        cards = []
        for q in ask.QUESTIONS:
            a = ask.answer(q, ctx)
            facts = "".join(f"<li>{e(f)}</li>" for f in a.facts)
            cards.append(
                '<div class="card answer">'
                f'<div class="sub">{e(q)}</div>'
                f"<p><b>{e(a.text)}</b></p>"
                + (f"<ul>{facts}</ul>" if facts else "")
                + f'<div class="sub">Source: {e(a.source)}'
                + (f" &middot; as of {e(a.as_of)}" if a.as_of else "")
                + ("" if a.known else " &middot; <b>not known</b>")
                + "</div></div>"
            )
        body = (
            f'<div class="card"><h2>Open items</h2><ul>{items or "<li>Nothing is open.</li>"}</ul>'
            f'<div class="sub">{e(ctx.eta)}</div></div>' + "".join(cards)
        )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>ERIC team page</title>
<meta http-equiv="Content-Security-Policy" content="{CSP}">
<style>{STYLE}</style></head><body>
<h1>ERIC</h1>{head}
<div class="sub">ERIC watches and tells. It changes nothing in the ETL. These five answers come from ERIC's latest check, with their facts and time shown. No model is used.</div>
{body}
<div class="sub"><a href="control_room.html">Open the Control Room</a></div>
</body></html>
"""


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--feed", type=Path, help="read the check from this folder instead of <root>/sandbox/pulse")
    ap.add_argument("--out", type=Path, help="where to write the page (default: team.html in the feed or pulse folder)")
    args = ap.parse_args(argv)
    ctx = load(args.root, args.feed)
    out = args.out or ((args.feed or (args.root / "sandbox" / "pulse")) / "team.html")
    out.write_text(page(ctx), encoding="utf-8")
    print(f"wrote {out.name}" + ("" if ctx is not None else " (no check yet)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
