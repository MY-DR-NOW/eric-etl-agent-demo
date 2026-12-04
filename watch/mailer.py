"""Eric's mail: off by default. In "file" mode every message is written to an outbox folder and nothing is sent.

Settings live in watch/eric_mail.json (a person writes it):
    {"mode": "file" | "send", "recipients": ["eric-list@..."], "send_on": ["FAIL", "ANOMALY", "DEADMAN"],
     "smtp_config": "C:\\ETL_PROJECT\\config\\config.json"}
In "send" mode the SMTP server, port, user, password and sender are read from the "smtp" block of that config file, the same block
the ETL and the storage monitor use, only at send time and only on the machine that sends. The password is never written to a
file, a log or an error message. STARTTLS with a verified certificate is required before the password is sent.
"""

from __future__ import annotations

import json
import os
import re
import smtplib
import ssl
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

# Default settings file: next to the code. On the VM run_eric_vm.bat points ERIC_MAIL_SETTINGS at a file
# outside C:\ERIC, so a reinstall never overwrites the recipients or the send switch.
SETTINGS_FILE = Path(__file__).with_name("eric_mail.json")


def settings_path() -> Path:
    """The settings file in use now: ERIC_MAIL_SETTINGS if set, else watch/eric_mail.json."""
    return Path(os.environ.get("ERIC_MAIL_SETTINGS") or SETTINGS_FILE)


MODES = {"file", "send"}
SEND_ON = {"FAIL", "ANOMALY", "WAIT", "PASS", "DEADMAN", "PULSE"}  # PULSE = ETL Pulse alerts (tools/pulse.py)
_ADDR_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
SMTP_KEYS = ("server", "username", "password", "from")

Transport = Callable[[Dict[str, Any], List[str], str], None]


@dataclass(frozen=True)
class MailSettings:
    mode: str
    recipients: Tuple[str, ...]
    send_on: Tuple[str, ...]
    smtp_config: str


def load_settings(path: Optional[Path] = None) -> MailSettings:
    """Strict: a bad mode, address or trigger is an error, never silently ignored. Missing file = file mode, no recipients."""
    path = settings_path() if path is None else path
    if not path.exists():
        return MailSettings("file", (), ("FAIL", "ANOMALY", "DEADMAN", "PULSE"), "")
    raw = json.loads(path.read_text(encoding="utf-8-sig"))  # PowerShell writes a BOM; accept it
    mode = raw.get("mode", "file")
    if mode not in MODES:
        raise ValueError("eric_mail.json: mode must be 'file' or 'send'")
    recipients = raw.get("recipients", [])
    if not isinstance(recipients, list) or not all(isinstance(a, str) and _ADDR_RE.match(a) for a in recipients):
        raise ValueError("eric_mail.json: recipients must be a list of e-mail addresses")
    send_on = raw.get("send_on", ["FAIL", "ANOMALY", "DEADMAN"])
    if not isinstance(send_on, list) or any(s not in SEND_ON for s in send_on):
        raise ValueError("eric_mail.json: send_on may hold FAIL, ANOMALY, WAIT, PASS, DEADMAN, PULSE")
    smtp_config = raw.get("smtp_config", "")
    if mode == "send" and (not recipients or not smtp_config):
        raise ValueError("eric_mail.json: send mode needs recipients and smtp_config")
    return MailSettings(mode, tuple(recipients), tuple(send_on), str(smtp_config))


def compose(sender: str, recipients: List[str], subject: str, body: str) -> str:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = subject
    msg.set_content(body)
    return msg.as_string()


def smtp_transport(smtp: Dict[str, Any], recipients: List[str], text: str) -> None:
    with smtplib.SMTP(str(smtp["server"]), int(smtp.get("port", 587)), timeout=60) as server:
        server.ehlo()
        server.starttls(context=ssl.create_default_context())
        server.ehlo()
        server.login(str(smtp["username"]), str(smtp["password"]))
        server.sendmail(str(smtp["from"]), recipients, text)


def _smtp_block(config_path: str) -> Dict[str, Any]:
    raw = json.loads(Path(config_path).read_text(encoding="utf-8"))
    smtp = raw.get("smtp") if isinstance(raw, dict) else None
    if not isinstance(smtp, dict) or any(not smtp.get(k) for k in SMTP_KEYS):
        raise ValueError("the smtp block of the config file is missing or incomplete")
    return smtp


def deliver(
    settings: MailSettings,
    subject: str,
    body: str,
    outbox: Path,
    now: datetime,
    transport: Transport = smtp_transport,
) -> str:
    """Write the message to the outbox; in send mode also send it. Returns a plain status that never holds a secret."""
    outbox.mkdir(parents=True, exist_ok=True)
    stem = f"mail_{now:%Y%m%d_%H%M%S}"
    if settings.mode == "file":
        text = compose("eric@localhost", list(settings.recipients) or ["nobody@localhost"], subject, body)
        (outbox / (stem + ".eml")).write_text(text, encoding="utf-8")
        return f"file mode: written to {stem}.eml, not sent"
    try:
        smtp = _smtp_block(settings.smtp_config)
    except (OSError, ValueError) as exc:
        return "not sent: " + (str(exc) if isinstance(exc, ValueError) else "config file not readable")
    text = compose(str(smtp["from"]), list(settings.recipients), subject, body)
    (outbox / (stem + ".eml")).write_text(text, encoding="utf-8")
    try:
        transport(smtp, list(settings.recipients), text)
    except Exception as exc:  # noqa: BLE001 - mail must never crash Eric; the text never holds the password
        return "not sent: " + type(exc).__name__
    return f"sent to {len(settings.recipients)} recipient(s); copy in {stem}.eml"


def should_send(settings: MailSettings, verdict: Optional[str], deadman_problem: bool) -> bool:
    return (verdict is not None and verdict in settings.send_on) or (deadman_problem and "DEADMAN" in settings.send_on)
