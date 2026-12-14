"""What people know about each table: the pipeline map. Read-only, and ERIC never writes it.

Two sources, both written by people: `pipeline_map.json` (owner, arrival window, size range, dependent reports, a note) and
`regimes.json` (which tables arrive empty or small by design). `info()` merges them for one table and says which source each fact
came from. A fact nobody recorded is None: ERIC says "not recorded" and never guesses. Entries are validated: text is plain,
short, and never read as an instruction.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping

HERE = Path(__file__).resolve().parent
MAP_FILE, REGIMES_FILE = HERE / "pipeline_map.json", HERE / "regimes.json"
_TEXT = re.compile(r"^[A-Za-z0-9_ ,.;:()'/%+\-]{1,200}$")
_NAME = re.compile(r"^[A-Za-z0-9_]{2,128}$")
FIELDS = ("owner", "arrival_window", "size_range_kb", "depends", "note")


class MapError(ValueError):
    pass


def _text(value: Any, where: str) -> str:
    if not isinstance(value, str) or not _TEXT.match(value):
        raise MapError(f"{where}: plain text up to 200 characters is required")
    return value


def load_map(path: Path = MAP_FILE) -> Dict[str, Dict[str, Any]]:
    """Validated entries keyed by lower-case table name. A missing file is an empty map; a bad entry is an error."""
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    tables = raw.get("tables", {}) if isinstance(raw, dict) else None
    if not isinstance(tables, dict):
        raise MapError("pipeline_map.json: 'tables' must be an object")
    out: Dict[str, Dict[str, Any]] = {}
    for name, entry in tables.items():
        if not _NAME.match(str(name)) or not isinstance(entry, dict):
            raise MapError(f"pipeline_map.json: bad table entry {str(name)[:40]!r}")
        extra = set(entry) - set(FIELDS)
        if extra:
            raise MapError(f"{name}: unknown field(s) {sorted(extra)}")
        clean: Dict[str, Any] = {}
        for f in ("owner", "arrival_window", "note"):
            if f in entry:
                clean[f] = _text(entry[f], f"{name}.{f}")
        if "size_range_kb" in entry:
            r = entry["size_range_kb"]
            if not (
                isinstance(r, list) and len(r) == 2 and all(isinstance(x, int) and x >= 0 for x in r) and r[0] <= r[1]
            ):
                raise MapError(f"{name}.size_range_kb: [low, high] whole numbers, low not above high")
            clean["size_range_kb"] = r
        if "depends" in entry:
            d = entry["depends"]
            if not (isinstance(d, list) and len(d) <= 20):
                raise MapError(f"{name}.depends: a list of up to 20 report names")
            clean["depends"] = [_text(x, f"{name}.depends") for x in d]
        out[str(name).lower()] = clean
    return out


def info(table: str, map_path: Path = MAP_FILE, regimes_path: Path = REGIMES_FILE) -> Dict[str, Any]:
    """Everything recorded about one table, with the source of each fact. Nothing is invented."""
    low = table.lower()
    entry = load_map(map_path).get(low, {})
    sources: List[str] = []
    out: Dict[str, Any] = {f: entry.get(f) for f in FIELDS}
    if entry:
        sources.append("pipeline_map.json")
    out["empty_by_design"] = None
    out["small_on"] = []
    out["regime"] = None
    if regimes_path.exists():
        data = json.loads(regimes_path.read_text(encoding="utf-8-sig"))
        for reg in data.get("regimes", []):
            if low in [str(t).lower() for t in reg.get("empty_ok", [])]:
                out["empty_by_design"], out["regime"] = True, str(reg.get("name"))
                out["regime_from"] = str(reg.get("from"))
                sources.append("regimes.json")
            if low in [str(t).lower() for t in reg.get("small_ok", [])]:
                out["small_on"] = [str(d) for d in reg.get("days", [])]
                out["regime"] = out["regime"] or str(reg.get("name"))
                sources.append("regimes.json")
    out["sources"] = sorted(set(sources))
    out["recorded"] = bool(sources)
    return out


def describe(i: Mapping[str, Any]) -> List[str]:
    """One plain line per fact, saying 'not recorded' for what is missing."""
    lines = []
    if i.get("empty_by_design"):
        lines.append(f"Arrives empty by design (regime '{i.get('regime')}', since {i.get('regime_from')}).")
    if i.get("small_on"):
        lines.append("Small by design on: " + ", ".join(i["small_on"]) + ".")
    for label, key in (("Owner", "owner"), ("Usual arrival", "arrival_window"), ("Note", "note")):
        lines.append(f"{label}: {i.get(key) or 'not recorded'}.")
    size = i.get("size_range_kb")
    lines.append("Usual size: " + (f"{size[0]} to {size[1]} KB." if size else "not recorded."))
    lines.append(
        "Reports that depend on it: " + (", ".join(i["depends"]) if i.get("depends") else "not recorded") + "."
    )
    return lines
