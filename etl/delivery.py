"""Alert delivery: send what Eric wrote to the outbox somewhere a person will see it.

Runs OUTSIDE Eric's cycle (Eric itself has no network). `deliver_outbox` takes each outbox .txt, re-checks it with the same
secret/SSN patterns Eric used, hands it to a `Sender`, and only then moves it to `alerts/delivered/`. A failed send leaves the
file in the outbox, so the next run retries it. Safe to run twice: delivered files are never sent again.

Senders:
- `SpoolSender`    writes a copy to a folder (a local stand-in for email or Teams; used for demos and tests).
- `NotConfigured`  the real email/Teams sender. It refuses to run until a credential is wired in from Key Vault at runtime.
                   No credential, address or URL belongs in this repository.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Dict, List, Optional, Protocol

from tools.scan_secrets import PATTERNS

LOG = logging.getLogger("etl.delivery")


class Sender(Protocol):
    def send(self, name: str, text: str) -> None: ...


class SendFailed(Exception):
    pass


class NotConfigured:
    """Placeholder for the real sender: fails closed rather than pretending to deliver."""

    def send(self, name: str, text: str) -> None:
        raise SendFailed("no real sender is configured; a credential must come from Key Vault at runtime")


class SpoolSender:
    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def send(self, name: str, text: str) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / name).write_text(text, encoding="utf-8")


def _unsafe(text: str) -> Optional[str]:
    for label, pattern in PATTERNS:
        if pattern.search(text):
            return label
    return None


def deliver_outbox(sandbox: Path, sender: Sender) -> Dict[str, List[str]]:
    outbox = sandbox / "alerts" / "outbox"
    done = sandbox / "alerts" / "delivered"
    result: Dict[str, List[str]] = {"delivered": [], "failed": [], "blocked": []}
    if not outbox.is_dir():
        return result
    for path in sorted(outbox.glob("*.txt")):
        text = path.read_text(encoding="utf-8")
        label = _unsafe(text)
        if label:  # never send it, never delete it: a person must look
            LOG.error("%s: not delivered, possible %s in text", path.name, label)
            result["blocked"].append(path.name)
            continue
        try:
            sender.send(path.name, text)
        except Exception as exc:  # noqa: BLE001 - any send problem means: keep the file, try again next time
            LOG.error("%s: delivery failed (%s); will retry", path.name, type(exc).__name__)
            result["failed"].append(path.name)
            continue
        done.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(done / path.name))
        result["delivered"].append(path.name)
    return result
