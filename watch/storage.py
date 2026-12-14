"""Storage headroom, read from the storage monitor's daily summary. Read-only, metadata only, and off until a folder is named.

The storage monitor (a separate program) keeps an exact copy of its daily summary as `summary_<date>.eml` in a folder of its own.
The summary ends with a machine-readable block ("STORAGE DASHBOARD DATA" ... "END DATA"). This module reads the newest such file
and turns the block into a small dict of sizes, levels and days to full. It needs no database login.

Safety:
  * Off unless the folder is named (ERIC_STORAGE_DIR, set by a person). Nothing is read otherwise.
  * Only the text part of one file is read, up to 2 MB. Attachments (the per-table CSV) are never opened.
  * Strict: a malformed known line rejects the whole file (None), so a damaged summary never becomes a wrong number.
  * The VM host name in disk lines is dropped; only the volume is kept. Table names are never read.
  * It never raises: any problem gives None, and ERIC says "not known".
"""

from __future__ import annotations

import email
import math
import re
from email import policy
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, cast

MAX_BYTES = 2_000_000
LEVELS = ("OK", "WARN", "CRITICAL")
_NUMBER = re.compile(r"^[0-9]+(?:\.[0-9]+)?$")
_DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_START = re.compile(r"^\s*STORAGE DASHBOARD DATA\b")
_END = re.compile(r"^\s*END DATA\s*$")


class StorageError(ValueError):
    pass


def _num(text: str, what: str) -> Optional[float]:
    s = text.strip()
    if s == "-":
        return None
    if _NUMBER.match(s):
        v = float(s)
        if math.isfinite(v):
            return v
    raise StorageError(f"{what} is not a number")


def _gb(mb: Optional[float]) -> Optional[float]:
    return None if mb is None else round(mb / 1024.0, 1)


def _level(text: str) -> str:
    s = text.strip().upper()
    return s if s in LEVELS else "UNKNOWN"


def parse_text(text: str) -> Dict[str, Any]:
    """The last data block in a summary's text. Raises StorageError when it is missing, cut or malformed."""
    lines = re.split(r"\r\n|\r|\n", text)
    starts = [i for i, ln in enumerate(lines) if _START.match(ln)]
    if not starts:
        raise StorageError("no data block")
    block: Optional[List[str]] = None
    for j in range(starts[-1] + 1, len(lines)):
        if _END.match(lines[j]):
            block = lines[starts[-1] + 1 : j]
            break
    if block is None:
        raise StorageError("the data block is cut")
    info: Dict[str, str] = {}
    databases: List[Dict[str, Any]] = []
    disks: List[Dict[str, Any]] = []
    for raw in block:
        line = raw.strip()
        if not line or set(line) == {"-"}:
            continue
        if "|" in line:
            parts = line.split("|")
            head = parts[0]
            if head == "database":
                if len(parts) < 11 or not parts[1].strip():
                    raise StorageError("malformed database line")
                used, cap = _num(parts[3], "used"), _num(parts[4], "max")
                growth, days = _num(parts[6], "growth"), _num(parts[7], "days to full")
                databases.append(
                    {
                        "name": parts[1].strip(),
                        "level": _level(parts[2]),
                        "used_gb": _gb(used),
                        "max_gb": _gb(cap) if cap and cap > 0 else None,
                        "pct_used": round(100.0 * used / cap, 1) if used is not None and cap and cap > 0 else None,
                        "growth_gb_per_day": None if growth is None else round(growth / 1024.0, 2),
                        "days_to_full": None if days is None else int(round(days)),
                    }
                )
            elif head == "disk":
                if len(parts) < 8 or not parts[1].strip() or not parts[2].strip():
                    raise StorageError("malformed disk line")
                size, free = _num(parts[4], "size"), _num(parts[6], "free")
                disks.append(
                    {  # the host name (parts[1]) is dropped on purpose
                        "volume": parts[2].strip()[:8],
                        "level": _level(parts[3]),
                        "size_gb": _gb(size) if size and size > 0 else None,
                        "free_gb": _gb(free),
                    }
                )
            continue
        m = re.match(r"^([a-z_]+)=(.*)$", line)
        if m:
            info[m.group(1)] = m.group(2).strip()
    day = info.get("date", "")
    if not _DATE.match(day):
        raise StorageError("no valid date")
    fmt = info.get("format", "")
    if fmt and fmt.split("/")[-1].split(".")[0] != "1":
        raise StorageError("unsupported format")
    levels = [d["level"] for d in databases] + [d["level"] for d in disks]
    overall = _level(info.get("overall", "")) if info.get("overall") else None
    if overall is None or overall == "UNKNOWN":
        overall = max((lv for lv in levels if lv in LEVELS), key=LEVELS.index, default="UNKNOWN")
    return {"date": day, "overall": overall, "databases": databases, "disks": disks}


def read_file(path: Path) -> Optional[Dict[str, Any]]:
    try:
        if path.stat().st_size > MAX_BYTES:
            return None
        msg = cast(EmailMessage, email.message_from_bytes(path.read_bytes(), policy=policy.default))  # type: ignore[arg-type]
        body = msg.get_body(preferencelist=("plain",))
        if body is None:
            return None
        return parse_text(str(body.get_content()))
    except (OSError, ValueError, LookupError, KeyError):  # StorageError is a ValueError
        return None


def read_latest(folder: Optional[Path]) -> Optional[Dict[str, Any]]:
    """The newest summary in the folder as a dict, or None (no folder named, nothing there, or the file is not readable)."""
    if folder is None:
        return None
    try:
        files = sorted(p for p in folder.glob("summary_*.eml") if p.is_file())
    except OSError:
        return None
    for p in reversed(files[-3:]):  # the newest; if it is damaged, an older one may still be good
        got = read_file(p)
        if got is not None:
            return got
    return None


def headroom_lines(reading: Mapping[str, Any]) -> List[str]:
    """Plain lines for the answer and the card. Sizes in GB; days to full only when the monitor gave one."""
    out: List[str] = []
    for d in reading.get("databases") or []:
        bits = [f"{d['name']}: {d['level']}"]
        if d.get("pct_used") is not None and d.get("used_gb") is not None and d.get("max_gb") is not None:
            bits.append(f"{d['pct_used']}% of its maximum used ({d['used_gb']} of {d['max_gb']} GB)")
        elif d.get("used_gb") is not None:
            bits.append(f"{d['used_gb']} GB used (no maximum recorded)")
        if d.get("days_to_full") is not None:
            bits.append(f"about {d['days_to_full']} days to full at the current growth")
        else:
            bits.append("days to full not known")
        out.append(", ".join(bits))
    for k in reading.get("disks") or []:
        if k.get("free_gb") is not None:
            of = f" of {k['size_gb']} GB" if k.get("size_gb") is not None else ""
            out.append(f"Disk {k['volume']}: {k['level']}, {k['free_gb']} GB free{of}")
    return out
