"""Shared look and plain-English wording for Eric's report pages (replay, scorecard, reports, operator).

Pure formatting: it computes nothing about the pipeline. Every value is escaped unless it is wrapped in `Raw`, so a table name
or a note can never inject markup. Pages are single self-contained HTML files with no scripts and no network use.
"""

from __future__ import annotations

import html
from datetime import date
from typing import Any, Iterable, Optional, Sequence, Tuple

VERDICT_WORDS = {
    "PASS": ("OK", "All usual files are in and nothing looks wrong."),
    "WAIT": ("Waiting", "Nothing is wrong yet, but some files are still due."),
    "ANOMALY": ("Look", "Something is unusual. A person should take a look."),
    "FAIL": ("Problem", "Something is wrong now. A person needs to act."),
}
_ICON = {"PASS": "✓", "WAIT": "…", "ANOMALY": "!", "FAIL": "✕"}

# code -> (short label, plain meaning)
CODE_WORDS = {
    "EMPTY_FILE": ("Empty file", "A file arrived with nothing in it and was not replaced within 30 minutes."),
    "EMPTY_RECENT": ("Empty file (just now)", "A file arrived empty in the last 30 minutes. It may still be filling."),
    "UNFINISHED_DOWNLOAD": ("Download stopped", "A download was interrupted and has not been redone."),
    "MISSING_AT_CUTOFF": ("Files missing at 08:00", "Usual files had still not arrived at the 08:00 cutoff."),
    "PACE_BEHIND": ("Slower than usual", "Far fewer files were in than usual at this time of day."),
    "LATE_COMPLETE": ("Finished late", "Every usual file arrived, but later than on a normal day."),
    "SIZE_SHORT": ("File much smaller", "A file is under half the size of its smallest recent copy."),
    "SIZE_GROWTH": ("File much larger", "A file is over twice the size of its largest recent copy."),
    "HISTORY_SHORT": ("Little history", "Fewer than 3 normal earlier days to compare with."),
    "SIZE_UNSTABLE": ("Size not checked", "These files vary too much in size to judge by size."),
    "WAIVED": ("Not waited for", "A person recorded that these files were not due that day."),
    "LOAD_FAILED": ("Load failed", "The ETL log shows a file failed to load and it was not loaded since."),
    "LOADED_SO_FAR": ("Loaded so far", "How many of the arrived files the ETL log shows as loaded."),
    "LOAD_LOG_BEHIND": ("Load list not current", "The load list does not reach this time, so loads are not judged."),
    "CUTOFF_MOVED": ("Later cutoff", "A recorded schedule sets a later cutoff for this day."),
    "EMPTY_THEN_DONE": ("Empty, then fixed", "A file arrived empty, then complete. No action needed."),
    "INTERRUPTED_THEN_DONE": ("Stopped, then redone", "A download stopped, then finished. No action needed."),
}

RISK_WORDS = {"low": "Low risk", "medium": "Medium risk", "high": "High risk"}

NAV = (
    ("today", "Eric today", "../today/today.html"),
    ("replay", "Mornings replayed", "../replay/replay.html"),
    ("scorecard", "Scorecard", "../shadow/scorecard.html"),
    ("reports", "Written reports", "../reports/reports.html"),
    ("operator", "Proposed actions", "../operator/operator.html"),
)

CSS = """
:root{--bg:#f6f8fa;--card:#fff;--ink:#1f2328;--mute:#59636e;--line:#d1d9e0;--accent:#0969da;
--pass:#1a7f37;--pass-bg:#dafbe1;--wait:#59636e;--wait-bg:#eaeef2;--anom:#8a5a00;--anom-bg:#fff1c2;--fail:#cf222e;--fail-bg:#ffebe9}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#0d1117;--card:#151b23;--ink:#e6edf3;--mute:#9198a1;
--line:#3d444d;--accent:#4493f8;--pass:#3fb950;--pass-bg:#12261e;--wait:#9198a1;--wait-bg:#212830;--anom:#d4a72c;--anom-bg:#2f2a12;
--fail:#f85149;--fail-bg:#3a1b1d}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,Arial,sans-serif}
.wrap{max-width:1120px;margin:0 auto;padding:20px 16px 48px}
h1{font-size:26px;line-height:1.2;margin:4px 0 6px}
h2{font-size:19px;margin:34px 0 10px}
h3{font-size:16px;margin:0}
.lead{color:var(--mute);margin:0 0 14px;max-width:70ch}
nav{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 16px}
nav a{padding:6px 12px;border:1px solid var(--line);border-radius:999px;color:var(--ink);text-decoration:none;background:var(--card);font-size:14px}
nav a[aria-current=page]{background:var(--accent);border-color:var(--accent);color:#fff}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:14px 0}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.card .n{font-size:28px;font-weight:650;line-height:1.1}
.card .l{font-size:13px;color:var(--mute);margin-top:2px}
.card.t-good .n{color:var(--pass)}.card.t-bad .n{color:var(--fail)}.card.t-warn .n{color:var(--anom)}
.box{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 16px;margin:12px 0}
.say{border-left:4px solid var(--accent)}
.say p{margin:6px 0}
.chip{display:inline-block;padding:1px 9px;border-radius:999px;font-size:13px;font-weight:600;white-space:nowrap;border:1px solid transparent}
.chip.PASS,.chip.hit,.chip.ok,.chip.approved,.chip.blocked{background:var(--pass-bg);color:var(--pass)}
.chip.WAIT,.chip.quiet,.chip.neutral{background:var(--wait-bg);color:var(--wait)}
.chip.ANOMALY,.chip.warn,.chip.incomplete{background:var(--anom-bg);color:var(--anom)}
.chip.FAIL,.chip.miss,.chip.bad,.chip.rejected{background:var(--fail-bg);color:var(--fail)}
.chip.fa{background:var(--anom-bg);color:var(--anom)}
.day{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin:12px 0}
.day header{display:flex;flex-wrap:wrap;justify-content:space-between;gap:6px;align-items:baseline;margin-bottom:8px}
.times{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:8px}
.time{border:1px solid var(--line);border-radius:8px;padding:8px 10px}
.time b{font-size:16px}
.mute{color:var(--mute)}.small{font-size:13px}
.why{margin:8px 0 0;padding-left:18px}.why li{margin:2px 0}
.tablewrap{overflow-x:auto;border:1px solid var(--line);border-radius:10px;background:var(--card)}
table{border-collapse:collapse;width:100%;min-width:560px}
th,td{padding:8px 10px;text-align:left;vertical-align:top;border-bottom:1px solid var(--line)}
th{font-size:13px;color:var(--mute);font-weight:600;background:var(--bg);white-space:nowrap}
tr:last-child td{border-bottom:0}
details{margin:10px 0}summary{cursor:pointer;font-weight:600}
.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:10px;margin-top:8px}
.col{border:1px solid var(--line);border-radius:8px;padding:8px 10px}
.col .who{font-weight:600;font-size:13px;color:var(--mute);margin-bottom:4px}
code{font-size:13px}
footer{margin-top:36px;color:var(--mute);font-size:13px;border-top:1px solid var(--line);padding-top:12px}
@media (max-width:600px){.wrap{padding:14px 12px 36px}h1{font-size:22px}}
"""


class Raw(str):
    """Text that is already safe HTML. Everything else is escaped."""


def esc(x: Any) -> Raw:
    return Raw(x) if isinstance(x, Raw) else Raw(html.escape("" if x is None else str(x)))


def nice_day(iso: str) -> str:
    """'2026-11-05' -> 'Thu 5 Nov 2026'. Anything that is not a date is shown as it is."""
    try:
        d = date.fromisoformat(iso)
    except ValueError:
        return iso
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b %Y')}"


def verdict_chip(verdict: str) -> Raw:
    word = VERDICT_WORDS.get(verdict, (verdict, ""))[0]
    return Raw(
        f"<span class='chip {esc(verdict)}' title='{esc(VERDICT_WORDS.get(verdict, ('', ''))[1])}'>{_ICON.get(verdict, '')} {esc(word)}</span>"
    )


def chip(text: str, kind: str, title: str = "") -> Raw:
    t = f" title='{esc(title)}'" if title else ""
    return Raw(f"<span class='chip {esc(kind)}'{t}>{esc(text)}</span>")


def stat(value: Any, label: str, tone: str = "") -> Raw:
    cls = f" t-{tone}" if tone else ""
    return Raw(f"<div class='card{cls}'><div class='n'>{esc(value)}</div><div class='l'>{esc(label)}</div></div>")


def cards(items: Iterable[Raw]) -> Raw:
    return Raw("<div class='cards'>" + "".join(items) + "</div>")


def say(*paragraphs: str, title: str = "In plain words") -> Raw:
    return Raw(f"<div class='box say'><b>{esc(title)}</b>" + "".join(f"<p>{esc(p)}</p>" for p in paragraphs) + "</div>")


def table(headers: Sequence[str], rows: Iterable[Sequence[Any]]) -> Raw:
    head = "".join(f"<th>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in rows)
    return Raw(f"<div class='tablewrap'><table><tr>{head}</tr>{body}</table></div>")


def details(summary: str, inner: str, open_: bool = False) -> Raw:
    return Raw(f"<details{' open' if open_ else ''}><summary>{esc(summary)}</summary>{inner}</details>")


def code_label(code: str) -> str:
    return CODE_WORDS.get(code, (code, ""))[0]


def code_meaning(code: str) -> str:
    return CODE_WORDS.get(code, ("", ""))[1]


def legend() -> Raw:
    items = "".join(
        f"<li>{verdict_chip(v)} {esc(VERDICT_WORDS[v][1])}</li>" for v in ("PASS", "WAIT", "ANOMALY", "FAIL")
    )
    return Raw(f"<ul class='why' style='list-style:none;padding:0'>{items}</ul>")


def page(
    title: str,
    lead: str,
    body: str,
    current: str,
    footer: str = "",
    own_links: Optional[Sequence[Tuple[str, str, str]]] = None,
) -> str:
    links = own_links if own_links is not None else NAV
    nav = "".join(
        f"<a href='{esc(href)}'{' aria-current=page' if key == current else ''}>{esc(label)}</a>"
        for key, label, href in links
    )
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{esc(title)}</title><style>{CSS}</style></head><body><div class='wrap'>"
        f"<nav aria-label='Eric pages'>{nav}</nav><h1>{esc(title)}</h1><p class='lead'>{esc(lead)}</p>"
        f"{body}<footer>{esc(footer)} Times are MST. These pages only read file-audit information (names, sizes, times). "
        "They change nothing in the pipeline or any database.</footer></div></body></html>"
    )
