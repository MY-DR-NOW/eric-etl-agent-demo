"""Write one report: check the payload, log exactly what is sent, call the writer, grade the words, fall back if needed.

Order of safety: (1) a payload that fails the allow-list is refused and nothing is sent; (2) the prompt that will be sent is
written to the payload log before any network call; (3) the writer's text is graded by plain rules; (4) any failure (no key,
timeout, bad reply, failed grade) falls back to the template, so a message is always produced. The Checker's verdict is not
touched by any of this.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from watch.providers import DEFAULT_TIMEOUT_S, TemplateWriter, Writer
from watch.report import check_payload
from watch.report_grader import grade_report


class PayloadRefused(Exception):
    def __init__(self, problems: List[str]) -> None:
        super().__init__("payload refused: " + "; ".join(problems))
        self.problems = problems


@dataclass
class ReportResult:
    writer: str
    text: str
    source: str  # the writer that produced the text: its own name, or "template" when it fell back
    graded_ok: bool
    problems: List[str] = field(default_factory=list)
    error: str = ""
    seconds: float = 0.0
    fell_back: bool = False
    raw_text: str = ""  # what the writer itself produced, kept for the page even when it was replaced


def log_sent(path: Optional[Path], writer: Writer, payload: Dict[str, Any], system: str, user: str) -> None:
    """Append what is about to leave the process: writer name, system prompt, user prompt. Never any key."""
    if path is None:
        return
    with open(str(path), "a", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {
                    "writer": writer.name,
                    "day": payload["day"],
                    "as_of": payload["as_of"],
                    "system": system,
                    "user": user,
                }
            )
            + "\n"
        )


def write_report(
    payload: Dict[str, Any], writer: Writer, payload_log: Optional[Path] = None, timeout: float = DEFAULT_TIMEOUT_S
) -> ReportResult:
    problems = check_payload(payload)
    if problems:
        raise PayloadRefused(problems)
    template = TemplateWriter()
    started = time.time()
    error = ""
    text = ""
    if not writer.available():
        error = "no key"
    else:
        system, user = writer.prompts(payload)
        if writer.name != "template":
            log_sent(payload_log, writer, payload, system, user)
        try:
            text = writer.write(payload, timeout)
        except Exception as exc:  # any failure falls back; the message is short and holds no key
            error = type(exc).__name__ + ": " + str(exc)[:120]
    graded: List[str] = grade_report(text, payload) if text else ["no_text"]
    if text and not graded:
        return ReportResult(writer.name, text, writer.name, True, [], "", time.time() - started, False, text)
    fallback = template.write(payload)
    return ReportResult(
        writer.name,
        fallback,
        "template",
        not grade_report(fallback, payload),
        graded,
        error,
        time.time() - started,
        True,
        text,
    )
