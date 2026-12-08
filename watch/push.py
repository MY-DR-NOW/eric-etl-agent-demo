"""ETL Pulse phone push (ntfy): every new CRITICAL alert, once, to the phone. Off unless watch/eric_mail.json has push.enabled true.

Settings live in the same file as the mail settings, under "push":
    {"enabled": false, "topic_file": "", "server": "https://ntfy.sh", "levels": ["CRITICAL"]}
The topic is a secret: it is read from topic_file (one line, letters, digits, - or _), used only in the request URL, and never
logged, printed, stored or returned. Failure reasons carry only an exception's class name. Standard library only.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from watch import mailer

TOPIC = re.compile(r"^[A-Za-z0-9_-]{20,64}$")
MAX_TEXT = 160
DEFAULTS: Dict[str, Any] = {"enabled": False, "topic_file": "", "server": "https://ntfy.sh", "levels": ["CRITICAL"]}
ALLOWED_LEVELS = ("CRITICAL",)

Sender = Callable[[str, str, str], Tuple[bool, str]]


def load_push_settings(path: Optional[Path] = None) -> Dict[str, Any]:
    """The push block of eric_mail.json, checked. Missing file or block = off. Raises ValueError on a bad value."""
    path = mailer.settings_path() if path is None else path
    cfg = dict(DEFAULTS)
    if path.exists():
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        block = raw.get("push") or {}
        if not isinstance(block, dict):
            raise ValueError("eric_mail.json: push must be an object")
        cfg.update(block)
    if not isinstance(cfg["enabled"], bool):
        raise ValueError("push.enabled must be true or false")
    if not isinstance(cfg["topic_file"], str):
        raise ValueError("push.topic_file must be a path")
    server = str(cfg["server"]).rstrip("/")
    if not server.startswith("https://"):
        raise ValueError("push.server must be an https address")
    cfg["server"] = server
    levels = cfg["levels"]
    if not isinstance(levels, list) or not levels or any(lv not in ALLOWED_LEVELS for lv in levels):
        raise ValueError("push.levels may only hold CRITICAL")
    return cfg


def make_sender(cfg: Dict[str, Any], opener: Callable[..., Any] = urllib.request.urlopen) -> Optional[Sender]:
    """None when push is off. Otherwise sender(title, body, priority) -> (ok, reason)."""
    if not cfg.get("enabled"):
        return None
    topic_path = str(cfg.get("topic_file") or "")
    if not topic_path or not Path(topic_path).is_file():
        raise ValueError("push topic file is missing")
    topic = Path(topic_path).read_text(encoding="utf-8-sig").strip()
    if not TOPIC.match(topic):
        raise ValueError("push topic file must hold one topic name of 20 to 64 letters, digits, - or _")
    url = "%s/%s" % (cfg["server"], topic)

    def send(title: str, body: str, priority: str = "5") -> Tuple[bool, str]:
        req = urllib.request.Request(
            url,
            data=body.encode("utf-8"),
            method="POST",
            headers={"Title": title, "Priority": priority, "Tags": "rotating_light"},
        )
        try:
            with opener(req, timeout=30) as resp:
                return (200 <= resp.status < 300), "HTTP %s" % resp.status
        except urllib.error.HTTPError as exc:
            return False, "HTTP %s" % exc.code
        except (urllib.error.URLError, OSError) as exc:
            return False, exc.__class__.__name__

    return send


def push_text(title: str, detail: str, todo: str, cause: str = "", drill: bool = False) -> Tuple[str, str]:
    """Title and body for one alert. The title is at most 160 characters in total, as the ETL's own push."""
    tag = "[DRILL] " if drill else ""
    head = f"{tag}ERIC CRITICAL: "
    room = MAX_TEXT - len(head)
    short = title if len(title) <= room else title[: max(room - 3, 0)] + "..."
    lines = [detail] + ([f"Cause: {cause}"] if cause else []) + [f"What to do: {todo}"]
    return head + short, "\n".join(lines)


def send_alert(alert: Any, sender: Sender, drill: bool = False) -> Tuple[bool, str]:
    title, body = push_text(alert.title, alert.detail, alert.todo, getattr(alert, "cause", "") or "", drill)
    return sender(title, body, "5")
