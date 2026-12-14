"""ERIC website v0 and Ask ERIC. Runs on this computer only (localhost); the team host is set up with IT later.

    python tools/web.py                       # http://127.0.0.1:8765  (reads sandbox/pulse)
    python tools/web.py --root <folder>       # read another ERIC folder, e.g. sandbox/drill for a practice run
    python tools/web.py --feed <folder>       # read the team feed copies (the folder that pulse --publish-feed fills)
    python tools/web.py --ask "Is everything OK right now?"     # answer one question in the terminal and exit

Pages: / (state, open items, the question box), /room (the Control Room), /health. No scripts, no outside requests, no cookies.
The server refuses to listen on anything but this computer, refuses any other Host header, and never stores a question's text
(it counts questions by tool only), so a typed value can not end up in a file. It reads ERIC's own files and changes nothing.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import parse_qs

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import pulse as run_pulse  # noqa: E402
from watch import ask  # noqa: E402
from watch import ask_model  # noqa: E402
from watch import forecast  # noqa: E402
from watch import pipeline_map  # noqa: E402
from watch import pulse as rules  # noqa: E402
from watch import runbook as runbook_mod  # noqa: E402
from watch import storage as storage_mod  # noqa: E402

LOOPBACK = ("127.0.0.1", "localhost", "::1")
MAX_BODY = 2048
CSP = "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
COLORS = run_pulse.COLORS
WORDS = run_pulse.WORDS


def _read_lines(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _storage(feed: Optional[Path]) -> Optional[Dict[str, Any]]:
    """The storage monitor's latest summary: the feed's storage.json, or the folder named in ERIC_STORAGE_DIR. None = not connected."""
    try:
        if feed is not None:
            f = feed / "storage.json"
            if f.exists() and f.stat().st_size <= storage_mod.MAX_BYTES:
                data = json.loads(f.read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else None
            return None
        folder = os.environ.get("ERIC_STORAGE_DIR", "").strip()
        return storage_mod.read_latest(Path(folder)) if folder else None
    except (OSError, ValueError):
        return None


def load_context(root: Path, feed: Optional[Path] = None) -> Optional[ask.Context]:
    """ERIC's latest check as a Context, or None when there is no check yet.

    Reads <root>/sandbox/pulse, or the team feed folder when feed is given (copies published by tools/pulse.py).
    """
    out = feed if feed is not None else root / "sandbox" / "pulse"
    latest = out / "latest.json"
    if not latest.exists():
        return None
    try:
        data = json.loads(latest.read_text(encoding="utf-8"))
        snap = data["snapshot"]
    except (ValueError, KeyError, OSError):
        return None
    alerts = list(data.get("alerts") or [])
    history = _read_lines(out / "history.jsonl")
    today = str(snap.get("now", ""))[:10]
    try:
        book = runbook_mod.load_runbook()
        objs = [rules.Alert(**a) for a in alerts]
        notes = runbook_mod.explain_all(book, objs, history, today)
    except (OSError, ValueError, TypeError):
        notes = {}
    state: Dict[str, Dict[str, Any]] = {}
    for rec in _read_lines(out / "would_have_done.jsonl"):
        if rec.get("date") == today:
            state[f"{rec.get('key')}|{rec.get('action')}"] = rec  # the latest line per proposal wins
    try:
        eta = forecast.eta_line(history, datetime.fromisoformat(str(snap["now"])).date(), forecast.marks(snap))
    except (ValueError, KeyError):
        eta = ""
    return ask.Context(
        snap,
        data.get("status") or {},
        alerts,
        run_pulse.facts(snap),
        notes,
        list(state.values()),
        eta,
        pipeline_map.info,
        _storage(feed),
        ask_model.load_picker(),
    )


def _e(text: Any) -> str:
    return html.escape(str(text), quote=True)


def page(ctx: Optional[ask.Context], answered: Optional[ask.Answer] = None) -> str:
    if ctx is None:
        body = '<div class="card">No check yet. ERIC has not written a check in this folder.</div>'
        head = ""
    else:
        worst = max(ctx.status.values(), key=lambda s: ask._RANK.get(s, 1)) if ctx.status else "UNKNOWN"
        head = (
            f'<span class="badge" style="background:{COLORS.get(worst, "#6b7280")}">'
            f"Overall: {_e(WORDS.get(worst, worst))} &middot; {len(ctx.alerts)} open</span>"
        )
        items = (
            "".join(f"<li><b>{_e(a.get('level'))}</b> {_e(a.get('title'))}</li>" for a in ctx.alerts)
            or "<li>Nothing is open.</li>"
        )
        body = f'<div class="card"><h2>Open items</h2><ul>{items}</ul><div class="sub">{_e(ctx.eta)}</div></div>'
    buttons = "".join(
        f'<form method="post" action="/ask" class="q"><input type="hidden" name="q" value="{_e(q)}">'
        f'<button type="submit">{_e(q)}</button></form>'
        for q in ask.QUESTIONS
    )
    reply = ""
    if answered is not None:
        facts = "".join(f"<li>{_e(f)}</li>" for f in answered.facts)
        reply = (
            '<div class="card answer">'
            f'<div class="sub">You asked: {_e(answered.question)}</div>'
            f"<p><b>{_e(answered.text)}</b></p>"
            + (f"<ul>{facts}</ul>" if facts else "")
            + f'<div class="sub">Source: {_e(answered.source)}'
            + (f" &middot; as of {_e(answered.as_of)}" if answered.as_of else "")
            + ("" if answered.known else " &middot; <b>not known</b>")
            + "</div></div>"
        )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>ERIC</title>
<style>
body{{font-family:Segoe UI,Arial,sans-serif;margin:20px 26px;color:#1f2328;background:#f6f8fa;max-width:960px}}
h1{{margin:0 0 6px;font-size:26px}} h2{{font-size:16px;margin:0 0 6px}}
.badge{{color:#fff;font-weight:700;border-radius:12px;padding:8px 16px;display:inline-block;margin:6px 0 12px}}
.card{{background:#fff;border-radius:8px;padding:12px 14px;margin:10px 0;box-shadow:0 1px 3px rgba(0,0,0,.1)}}
.sub{{color:#57606a;font-size:13px}} .answer{{border-left:6px solid #2b6cb0}}
.q{{display:inline-block;margin:3px 4px 3px 0}} button{{padding:6px 10px;border:1px solid #8c959f;border-radius:6px;background:#fff;cursor:pointer}}
input[type=text]{{width:70%;padding:7px;border:1px solid #8c959f;border-radius:6px}}
</style></head><body>
<h1>ERIC</h1>{head}
<div class="sub">ERIC watches and tells. It changes nothing in the ETL. Answers come from its latest check, with the facts and their time shown.</div>
{body}
<div class="card"><h2>Ask ERIC</h2>
<form method="post" action="/ask"><input type="text" name="q" maxlength="{ask.MAX_QUESTION}" placeholder="Ask about a table, the morning set or the open problems">
<button type="submit">Ask</button></form>
<div style="margin-top:8px">{buttons}</div></div>
{reply}
<div class="sub"><a href="/room">Open the Control Room</a> &middot; Do not type patient information here. ERIC never needs it.</div>
</body></html>"""


class Handler(BaseHTTPRequestHandler):
    root: Path = ROOT
    port: int = 0
    feed: Optional[Path] = None

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        return host in {f"{h}:{self.port}" for h in ("127.0.0.1", "localhost")} or host in {f"[::1]:{self.port}"}

    def _send(self, code: int, body: str, ctype: str = "text/html; charset=utf-8") -> None:
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        if not self._host_ok():
            return self._send(400, "bad host", "text/plain; charset=utf-8")
        path = self.path.split("?")[0]
        if path == "/":
            return self._send(200, page(load_context(self.root, self.feed)))
        if path == "/health":
            return self._send(200, "ok", "text/plain; charset=utf-8")
        if path == "/room":
            room = (self.feed or self.root / "sandbox" / "pulse") / "control_room.html"
            if room.exists():
                return self._send(200, room.read_text(encoding="utf-8"))
            return self._send(404, "No Control Room page yet.", "text/plain; charset=utf-8")
        return self._send(404, "not found", "text/plain; charset=utf-8")

    def do_POST(self) -> None:  # noqa: N802
        if not self._host_ok():
            return self._send(400, "bad host", "text/plain; charset=utf-8")
        if self.path.split("?")[0] != "/ask":
            return self._send(404, "not found", "text/plain; charset=utf-8")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            if 0 < length <= 65536:  # read and drop a modest body so the sender sees the answer, not a reset
                self.rfile.read(length)
            self.close_connection = True
            return self._send(413, "question too long", "text/plain; charset=utf-8")
        form = parse_qs(self.rfile.read(length).decode("utf-8", "replace"))
        question = (form.get("q") or [""])[0]
        ctx = load_context(self.root, self.feed)
        if ctx is None:
            return self._send(200, page(None))
        result = ask.answer(question, ctx)
        self._count(result)
        return self._send(200, page(ctx, result))

    def _count(self, result: ask.Answer) -> None:
        """Count questions by tool only. The text is never stored."""
        try:
            d = self.root / "sandbox" / "web"
            d.mkdir(parents=True, exist_ok=True)
            with open(str(d / "asked.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {"at": datetime.now().isoformat(timespec="seconds"), "tool": result.tool, "known": result.known}
                    )
                    + "\n"
                )
        except OSError:
            pass

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        print(f"{self.command} {self.path.split('?')[0]}")


def serve(root: Path, host: str, port: int, feed: Optional[Path] = None) -> int:
    if host not in LOOPBACK:
        print(
            "refused: v0 listens on this computer only. The team host is set up with IT (see docs/eric-next-plan.md)."
        )
        return 2
    Handler.root = root
    Handler.feed = feed
    server = HTTPServer((host, port), Handler)
    Handler.port = server.server_address[1]
    print(f"ERIC website on http://{host}:{Handler.port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=ROOT, help="the ERIC folder to read (default: this repo)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--feed", type=Path, help="read the team feed folder (copies published by pulse --publish-feed)")
    ap.add_argument("--ask", help="answer one question in the terminal and exit")
    args = ap.parse_args(argv)
    if args.ask is not None:
        ctx = load_context(args.root, args.feed)
        if ctx is None:
            print("No check yet in this folder.")
            return 1
        a = ask.answer(args.ask, ctx)
        print(a.text)
        for f in a.facts:
            print(f"  - {f}")
        print(f"source: {a.source}; as of {a.as_of or 'unknown'}" + ("" if a.known else "; not known"))
        return 0
    return serve(args.root, args.host, args.port, args.feed)


if __name__ == "__main__":
    raise SystemExit(main())
