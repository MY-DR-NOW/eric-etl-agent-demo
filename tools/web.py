"""ERIC website v0 and Ask ERIC. Runs on this computer only (localhost); the team host is set up with IT later.

    python tools/web.py                       # http://127.0.0.1:8765  (reads sandbox/pulse)
    python tools/web.py --root <folder>       # read another ERIC folder, e.g. sandbox/drill for a practice run
    python tools/web.py --feed <folder>       # read the team feed copies (the folder that pulse --publish-feed fills)
    python tools/web.py --ask "Is everything OK right now?"     # answer one question in the terminal and exit
    python tools/web.py --approvals           # also serve /approvals: named people approve what ERIC proposes (see below)

Pages: / (state, open items, the question box), /room (the Control Room), /health, and with --approvals, /approvals. No scripts, no
outside requests, no cookies. The server refuses to listen on anything but this computer (the team host is the one exception, below),
refuses any other Host header, and never stores a question's text (it counts questions by tool only), so a typed value can not end
up in a file. Without --approvals it reads ERIC's own files and changes nothing.

Approvals (off unless --approvals): the page shows each proposal with its checks and what could be undone. A person on the approvers
list (`watch/identity.py`, kept outside the repo) can approve or reject it. The person is the signed-in user, never a typed name. On this
computer the page opens only with the start-up key that is printed in the window that started the site (another user or program on the
same machine does not have it). Every form carries that token and the request must come from this page. After the last needed approval ERIC carries the action out
only if every gate in `watch/writes.py` is open (writes switch, written approval, connection, fresh re-check); otherwise it records
the approval and says nothing was carried out. The kill switch stops all of it.

Team host (set up with IT): listens beyond this computer only when ERIC_TEAM_HOST=on, ERIC_AUTH=proxy, ERIC_TRUSTED_PROXY (the
proxy's address) and ERIC_TEAM_HOSTNAME are all set. Then every request must come from the trusted proxy address and carry the
Host the proxy uses, and the sign-in name is read from the proxy's header. TLS is the proxy's job.
"""

from __future__ import annotations

import argparse
import hmac
import html
import json
import os
import secrets
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import pulse as run_pulse  # noqa: E402
from tools import pulse_collect  # noqa: E402
from watch import actions  # noqa: E402
from watch import approval_queue  # noqa: E402
from watch import identity  # noqa: E402
from watch import killswitch  # noqa: E402
from watch import ask  # noqa: E402
from watch import ask_model  # noqa: E402
from watch import forecast  # noqa: E402
from watch import pipeline_map  # noqa: E402
from watch import pulse as rules  # noqa: E402
from watch import runbook as runbook_mod  # noqa: E402
from watch import storage as storage_mod  # noqa: E402
from watch import writes  # noqa: E402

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


def approvals_page(
    items: Sequence[approval_queue.Entry],
    label: str,
    gates: Sequence[str],
    env_name: str,
    token: str,
    message: str = "",
) -> str:
    """The approvals page. Every value is escaped; only names, labels, times and fixed words are shown."""
    state = ("Writes are OFF: " + "; ".join(gates)) if gates else f"Writes are ON for {env_name}"
    who = (
        f"You are signed in as {label}."
        if label
        else "You are not on the approvers list: you can look, you can not approve."
    )
    cards = []
    for e in reversed(list(items)[-30:]):
        have = ", ".join(e.approvals) or "none yet"
        if e.action == "REGISTRY_RESET":
            undo = writes.ROLLBACK
            what = (
                "Ask the ETL to retry one failed file (reset its registry row to PENDING). ERIC loads nothing itself."
            )
        else:
            undo = (
                "Nothing in any system changes. The drafted row is marked accepted; a person enters it in the tracker."
            )
            what = "Accept a drafted tracker row."
        blockers = "" if e.certain else f"<div class='sub'>Not approvable yet: {_e('; '.join(e.blockers))}</div>"
        form = ""
        if label and e.status == approval_queue.PENDING and e.certain and label not in e.approvals:
            hidden = f'<input type="hidden" name="id" value="{_e(e.id)}"><input type="hidden" name="token" value="{_e(token)}">'
            form = (
                f'<form method="post" action="/approve" class="q">{hidden}<button type="submit">Approve</button></form>'
                f'<form method="post" action="/reject" class="q">{hidden}<button type="submit">Reject</button></form>'
            )
        cards.append(
            '<div class="card">'
            f"<h2>{_e(e.title)}</h2>"
            f'<div class="sub">{_e(what)}</div>'
            f"<div>Environment: <b>{_e(e.env)}</b> &middot; table: {_e(e.table or 'none')} &middot; status: <b>{_e(e.status)}</b>"
            f" &middot; approvals: {_e(have)} (need {e.needed}) &middot; valid until {_e(e.expires.replace('T', ' '))}</div>"
            f'<div class="sub">If it goes wrong: {_e(undo)}</div>{blockers}{form}</div>'
        )
    body = "".join(cards) or '<div class="card">Nothing is waiting for approval.</div>'
    note = f'<div class="card answer"><b>{_e(message)}</b></div>' if message else ""
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>ERIC approvals</title>
<style>
body{{font-family:Segoe UI,Arial,sans-serif;margin:20px 26px;color:#1f2328;background:#f6f8fa;max-width:960px}}
h1{{margin:0 0 6px;font-size:26px}} h2{{font-size:16px;margin:0 0 6px}}
.card{{background:#fff;border-radius:8px;padding:12px 14px;margin:10px 0;box-shadow:0 1px 3px rgba(0,0,0,.1)}}
.sub{{color:#57606a;font-size:13px}} .answer{{border-left:6px solid #2b6cb0}}
.q{{display:inline-block;margin:6px 6px 0 0}} button{{padding:6px 12px;border:1px solid #8c959f;border-radius:6px;background:#fff;cursor:pointer}}
</style></head><body>
<h1>ERIC approvals</h1>
<div class="sub">{_e(state)}. {_e(who)} ERIC acts only on what is shown here, only after the approvals it needs, and the kill switch stops it.</div>
{note}{body}
<div class="sub"><a href="/">Back</a> &middot; Do not type patient information anywhere on this site.</div>
</body></html>"""


class Handler(BaseHTTPRequestHandler):
    root: Path = ROOT
    port: int = 0
    feed: Optional[Path] = None
    approvals: bool = False
    team: bool = False
    token: str = ""
    approvers: Dict[str, str] = {}

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        if self.team:
            return host == os.environ.get("ERIC_TEAM_HOSTNAME", "").strip().lower() and bool(host)
        return host in {f"{h}:{self.port}" for h in ("127.0.0.1", "localhost")} or host in {f"[::1]:{self.port}"}

    def _peer_ok(self) -> bool:
        """On the team host every request must come from the trusted proxy. Locally there is nothing to check."""
        return (not self.team) or self.client_address[0] == os.environ.get("ERIC_TRUSTED_PROXY", "").strip()

    def _who(self) -> identity.Who:
        mode = "proxy" if self.team else identity.mode_of()
        return identity.who(self.approvers, mode, self.client_address[0], dict(self.headers.items()))

    def _key_ok(self) -> bool:
        """On this computer /approvals opens only with the start-up key printed in the window that started the site."""
        given = (parse_qs(urlsplit(self.path).query).get("key") or [""])[0]
        return hmac.compare_digest(given, self.token)

    def _same_origin(self) -> bool:
        """A form post must come from this site's own page: a Host check alone does not stop another website posting here."""
        host = (self.headers.get("Host") or "").strip().lower()
        origin = (self.headers.get("Origin") or "").strip().lower()
        if origin:
            return origin in (f"http://{host}", f"https://{host}")
        ref = (self.headers.get("Referer") or "").strip().lower()
        return bool(ref) and (ref.startswith(f"http://{host}/") or ref.startswith(f"https://{host}/"))

    def _form(self) -> Optional[Dict[str, List[str]]]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            if 0 < length <= 65536:  # read and drop a modest body so the sender sees the answer, not a reset
                self.rfile.read(length)
            self.close_connection = True
            self._send(413, "question too long", "text/plain; charset=utf-8")
            return None
        return parse_qs(self.rfile.read(length).decode("utf-8", "replace"))

    def _approvals_html(self, message: str = "") -> str:
        now = datetime.now()
        env_name = writes.target_env()
        return approvals_page(
            approval_queue.entries(self.root, now),
            self._who().label,
            writes.closed_gates(self.root, env_name, now),
            env_name,
            self.token,
            message,
        )

    def _recheck(self, now: datetime) -> writes.Recheck:
        """A re-check built from a fresh look at the ETL's files, taken only when a write is really about to happen."""

        def run(entry: approval_queue.Entry, attempts: Mapping[str, int]) -> List[actions.Check]:
            # On the ETL's own machine: look at its files now. Anywhere else: the share copy, which must be recent.
            age: Optional[int] = None
            if self.feed is not None:
                try:
                    snap = json.loads((self.feed / "latest.json").read_text(encoding="utf-8"))["snapshot"]
                except (OSError, ValueError, KeyError):
                    return [actions.Check("the check is available", actions.FAIL, "no readable check copy")]
                age = writes.MAX_COPY_AGE_MINUTES
            else:
                snap = pulse_collect.collect(now)
            ready = set(str(t) for t in snap["audit_ready"]) if isinstance(snap.get("audit_ready"), list) else None
            done = writes.executed_tables(self.root, f"{now:%Y-%m-%d}")
            return writes.recheck_from_snapshot(snap, now, ready, done, None, age)(entry, attempts)

        return run

    def _after_approval(self, pid: str, label: str, now: datetime) -> str:
        e = approval_queue.get(self.root, pid, now)
        if e is None or e.status != approval_queue.APPROVED:
            return "Approval recorded. More approvals are needed before ERIC can act."
        if e.action == "OPEN_TRACKER_ROW":
            try:
                changed = actions.accept_draft(self.root, e.key, label, now)
            except killswitch.KillSwitchOn:
                return "Approval recorded. The kill switch is on, so nothing was carried out."
            approval_queue.finish(
                self.root, pid, changed, "draft marked accepted" if changed else "no draft row found", now
            )
            return "Draft marked accepted. Enter it in the tracker." if changed else "No draft row was found for it."
        try:
            res = writes.execute(self.root, pid, now, self._recheck(now))
        except killswitch.KillSwitchOn:
            return "Approval recorded. The kill switch is on, so nothing was carried out."
        if res.status == "closed":
            return "Approval recorded. Nothing was carried out because: " + res.detail + "."
        return ("Done. " if res.ok else "Not done. ") + res.detail + "."

    def _act(self, verb: str) -> None:
        form = self._form()  # read the body first, so a refusal is never a reset connection
        if form is None:
            return None
        if not self.approvals:
            return self._send(404, "not found", "text/plain; charset=utf-8")
        token = (form.get("token") or [""])[0]
        if not self._same_origin() or not hmac.compare_digest(token, self.token):
            return self._send(403, "refused: this form did not come from this page", "text/plain; charset=utf-8")
        label = self._who().label
        pid = (form.get("id") or [""])[0]
        now = datetime.now()
        if verb == "approve":
            ok, msg = approval_queue.approve(self.root, pid, label, now)
            if ok:
                msg = self._after_approval(pid, label, now)
        else:
            ok, msg = approval_queue.reject(self.root, pid, label, now)
        return self._send(200, self._approvals_html(msg[:1].upper() + msg[1:] + ("" if msg.endswith(".") else ".")))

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
        if not self._peer_ok():
            return self._send(403, "refused", "text/plain; charset=utf-8")
        path = self.path.split("?")[0]
        if path == "/approvals" and self.approvals:
            if not self.team and not self._key_ok():
                return self._send(
                    403, "open the address printed in the window that started ERIC", "text/plain; charset=utf-8"
                )
            return self._send(200, self._approvals_html())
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
        if not self._peer_ok():
            return self._send(403, "refused", "text/plain; charset=utf-8")
        route = self.path.split("?")[0]
        if route in ("/approve", "/reject"):
            return self._act(route[1:])
        if route != "/ask":
            return self._send(404, "not found", "text/plain; charset=utf-8")
        form = self._form()
        if form is None:
            return None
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


def team_host_ready(env: Mapping[str, str]) -> bool:
    """True only when every setting the team host needs is present. Anything missing keeps the site on this computer."""
    return (
        env.get("ERIC_TEAM_HOST", "").strip().lower() == "on"
        and env.get("ERIC_AUTH", "").strip().lower() == "proxy"
        and bool(env.get("ERIC_TRUSTED_PROXY", "").strip())
        and bool(env.get("ERIC_TEAM_HOSTNAME", "").strip())
    )


def serve(root: Path, host: str, port: int, feed: Optional[Path] = None, approvals: bool = False) -> int:
    team = host not in LOOPBACK
    if team and not team_host_ready(os.environ):
        print(
            "refused: this site listens on this computer only. The team host needs ERIC_TEAM_HOST=on, ERIC_AUTH=proxy, "
            "ERIC_TRUSTED_PROXY and ERIC_TEAM_HOSTNAME (set up with IT, see docs/eric-next-plan.md)."
        )
        return 2
    Handler.root = root
    Handler.feed = feed
    Handler.approvals = approvals
    Handler.team = team
    Handler.token = secrets.token_urlsafe(16)  # a new one each time the site starts
    Handler.approvers = identity.approvers_from_env()
    server = HTTPServer((host, port), Handler)
    Handler.port = server.server_address[1]
    print(f"ERIC website on http://{host}:{Handler.port}  (Ctrl+C to stop)")
    if approvals and not team:
        print(
            f"Approvals page (keep this address to yourself): http://{host}:{Handler.port}/approvals?key={Handler.token}"
        )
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
    ap.add_argument(
        "--approvals", action="store_true", help="also serve /approvals (named people approve what ERIC proposes)"
    )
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
    return serve(args.root, args.host, args.port, args.feed, args.approvals)


if __name__ == "__main__":
    raise SystemExit(main())
