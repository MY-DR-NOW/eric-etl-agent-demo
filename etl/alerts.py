"""PHI-safe alerts.

Every alert passes two guards before it is written:
1. Field whitelist: only operational fields (file names, counts, statuses) are
   accepted. Passing any other field (a row, a name, a DOB) raises an error.
2. Pattern scan: the rendered text is checked with the secret/SSN scanner.

Sandbox delivery writes one .txt per alert to the outbox folder. Real delivery
(SMTP / Teams) plugs in at deliver() later. Its credentials come from Key Vault
at runtime, never from a file.
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Union

from tools.scan_secrets import PATTERNS

LOG = logging.getLogger("etl.alerts")

FieldValue = Union[str, int, float, None, List[str]]

ALLOWED_FIELDS = frozenset(
    {
        "run_id",
        "status",
        "file_name",
        "file_size_kb",
        "received_at",
        "files_received",
        "files_loaded",
        "files_failed",
        "files_skipped",
        "source_rows",
        "bad_rows",
        "rows_inserted",
        "rows_updated",
        "message",
        "files",  # list of pre-formatted per-file count lines
        "rejects",  # list of "file line N: reason" (column names only)
    }
)


class AlertBlocked(ValueError):
    """Raised when an alert would carry something it must not."""


def render(subject: str, fields: Dict[str, FieldValue]) -> str:
    extra = sorted(set(fields) - ALLOWED_FIELDS)
    if extra:
        raise AlertBlocked(f"alert field(s) not allowed: {extra}")
    lines = [subject, ""]
    for key, value in fields.items():
        if isinstance(value, list):
            lines.append(f"{key}:")
            lines.extend(f"  - {item}" for item in value)
        else:
            lines.append(f"{key}: {value}")
    body = "\n".join(lines) + "\n"
    for label, pattern in PATTERNS:
        if pattern.search(body):
            raise AlertBlocked(f"alert blocked: possible {label} in alert text")
    return body


def send_alert(outbox: Path, kind: str, subject: str, fields: Dict[str, FieldValue]) -> Path:
    body = render(subject, fields)
    outbox.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = outbox / f"{stamp}-{kind}.txt"
    path.write_text(body, encoding="utf-8")
    LOG.info("alert %s written: %s", kind, path.name)
    return path
