"""Run ON THE VM: build ETL Pulse's snapshot from the ETL's own files. Reads only, never changes a file it reads.

    python tools/pulse_collect.py --out sandbox/pulse/snapshot.json

What is kept (and nothing else): times, counts, table names, run ids, load ids and fixed status words. Message text, SQL and file
contents are never copied. Sources (each can be moved with an environment variable):
  ERIC_ETL_LOG       C:\\ETL_PROJECT\\logs\\etl_log.csv                 today's completed / failed loads, run summaries, schema lines
  ERIC_ETL_LOCK      C:\\ETL_PROJECT\\etl_pipeline.lock                 present, last refresh, start time, run label
  ERIC_POLLER_DIR    C:\\ETL_PROJECT\\afternoon                         poller.log (last tick, results) and state.json (failed loads)
  ERIC_GATE_STATE    C:\\ETL_PROJECT\\file_audit\\etl_load_state.json   which morning messages were recorded today
  ERIC_AUDIT_LOG     C:\\ETL_PROJECT\\file_audit\\events.jsonl          last write time only
  ERIC_SFTP_LOGS     the downloader's log folder on the share           today's runs: time, downloaded / failed / skipped, finished
A source that cannot be read is marked "readable": false; Eric reports that as its own alert instead of guessing.

Optional inputs, all OFF unless a person sets them (new reads ship switched off):
  ERIC_READ_AUDIT_STAGES=1   also read the audit log's own lines (names, status words and sizes only) and list the tables whose latest
                             copy today is complete and non-empty, as "audit_ready" (for the reload checks)
  ERIC_READ_CONN             a read-only connection text (kept in the machine's settings, never in a file here): one query lists the
                             attempt count of each FAILED file in the ETL's file registry, as "registry_attempts". Names and counts only.
  ERIC_NIGHT_DIR             the folder holding the night control's state files (night_state.json, night_restore_state.json, and their
                             _shadow twins). Read-only; gives "night": the night key, whether the list was switched, and the times the
                             ETL restored or gave up. Names, times and flags only. For the Level 3 dry run.
Any one failing leaves its key out; the snapshot is otherwise exactly as before.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.extract_load_log import LIMIT, NAME  # noqa: E402
from watch import events as events_mod  # noqa: E402

DEFAULT_PATHS = {
    "ERIC_ETL_LOG": r"C:\ETL_PROJECT\logs\etl_log.csv",
    "ERIC_ETL_LOCK": r"C:\ETL_PROJECT\etl_pipeline.lock",
    "ERIC_POLLER_DIR": r"C:\ETL_PROJECT\afternoon",
    "ERIC_GATE_STATE": r"C:\ETL_PROJECT\file_audit\etl_load_state.json",
    "ERIC_AUDIT_LOG": r"C:\ETL_PROJECT\file_audit\events.jsonl",
    "ERIC_SFTP_LOGS": r"\\zz010pswf000.livn.local\Shares\MY DR NOW Analytics\Epic\SFTP_Downloads\logs",
}

LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}), ([A-Z_]+), ([A-Z_]+), (.*)$")
COUNT = re.compile(r"\b(src|stg|final|bad)=([\d,]+)")
RUN_ID = re.compile(r"run_id=(\d+)")
RUN_COUNTS = re.compile(r"(\d+) success, (\d+) failed, (\d+) skipped")
SCHEMA_TARGET = re.compile(r"^(STG|PROD):")
WORD = re.compile(r"^[A-Z_]{1,40}$")
LABEL = re.compile(r"^[a-z0-9 _\-]{1,40}$")
POLLER_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}) (.*)$")
TICK = re.compile(r"tick result: ([A-Z_]{1,20})")
SFTP_NAME = re.compile(r"^daily_sftp_(\d{8})(?:_\d{6})?\.log$")
# The downloader's summary is "Downloaded   : 0" (current) or "0 downloaded" (older); both are read, the last one in the tail wins.
SFTP_COLON = re.compile(r"\b(Downloaded|Failed|Skipped)\s*:\s*([\d,]+)\b", re.IGNORECASE)
SFTP_WORDS = re.compile(r"\b([\d,]+) (downloaded|failed|skipped)\b", re.IGNORECASE)
TAIL_BYTES = 16 * 1024 * 1024
TIMEOUT = re.compile(r"timeout|timed out", re.IGNORECASE)
CAUSE_WORD = re.compile(r"^[A-Z_]{1,40}$")


def _int(text: str) -> int:
    return int(text.replace(",", ""))


def _tail_lines(path: Path, max_bytes: int) -> List[str]:
    with open(str(path), "rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        fh.seek(max(0, size - max_bytes))
        data = fh.read()
    lines = data.decode("utf-8-sig", errors="replace").splitlines()
    return lines[1:] if size > max_bytes else lines  # the first line of a cut tail is partial


def _mtime(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds")


def cause_word(part: str, msg: str) -> str:
    """One fixed word for why a line failed. The message itself is read here and never kept."""
    if LIMIT.search(msg):
        return "REQUEST_LIMIT"
    if part == "FILE_COPY":
        return "FILE_COPY"
    if "INSERT FAILED" in msg:
        return "INSERT_FAILED"
    if "MERGE FAILED" in msg:
        return "MERGE_FAILED"
    if "Transform FAILED" in msg:
        return "TRANSFORM_FAILED"
    if TIMEOUT.search(msg):
        return "TIMEOUT"
    return "OTHER"


def parse_etl_lines(lines: Iterable[str], today: date) -> Dict[str, Any]:
    """Today's facts from the ETL log. Lines that start with today's date but do not have the known shape are counted, not read."""
    day = today.isoformat()
    out: Dict[str, Any] = {
        "readable": True,
        "last_line": None,
        "lines_today": 0,
        "unparsed_today": 0,
        "runs": [],
        "loaded": [],
        "failed": [],
        "schema": [],
    }
    for raw in lines:
        text = raw.rstrip("\r\n")
        m = LINE.match(text)
        if not m:
            if text.startswith(day):
                out["unparsed_today"] += 1
            continue
        ts, part, status, msg = m.group(1), m.group(2), m.group(3), m.group(4)
        if ts[:10] != day:
            continue
        out["lines_today"] += 1
        out["last_line"] = ts
        if part == "PIPELINE" and status == "END" and msg.startswith("Completed "):
            f = NAME.search(msg)
            if f:
                rec: Dict[str, Any] = {"ts": ts, "table": f.group(1)}
                for k, v in COUNT.findall(msg):
                    rec[k] = _int(v)
                out["loaded"].append(rec)
        elif status == "FAILED":
            f = NAME.search(msg)
            if f:
                cause = cause_word(part, msg)
                if not CAUSE_WORD.match(cause):  # defensive: only fixed words leave this function
                    cause = "OTHER"
                out["failed"].append({"ts": ts, "table": f.group(1), "cause": cause})
        if part == "PIPELINE_RUN" and status in (
            "SUCCESS",
            "FAILED",
        ):  # "Created ... run_id=N" (INFO) is not a finished run
            rid, counts = RUN_ID.search(msg), RUN_COUNTS.search(msg)
            if rid:
                run: Dict[str, Any] = {"ts": ts, "run_id": int(rid.group(1)), "status": status}
                if counts:
                    run.update(success=int(counts.group(1)), failed=int(counts.group(2)), skipped=int(counts.group(3)))
                out["runs"].append(run)
        if part == "SCHEMA" and status in ("SUCCESS", "FAILED", "ERROR"):
            t = SCHEMA_TARGET.match(msg)
            if t:
                out["schema"].append({"ts": ts, "target": t.group(1), "status": status})
    return out


def read_etl(path: Path, today: date) -> Dict[str, Any]:
    try:
        return parse_etl_lines(_tail_lines(path, TAIL_BYTES), today)
    except OSError:
        return {"readable": False}


def read_lock(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {"readable": True, "present": False}
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace").strip()[:200]
        mtime = _mtime(path)
    except OSError:
        return {"readable": False, "present": True}
    first, _, rest = text.partition(" ")
    started: Optional[str] = None
    try:
        started = datetime.fromisoformat(first).isoformat(timespec="seconds")
    except ValueError:
        rest = text
    label = rest.strip().lower()
    return {
        "readable": True,
        "present": True,
        "mtime": mtime,
        "started": started,
        "label": label if LABEL.match(label) else "other",
    }


def read_poller(folder: Path, today: date) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "readable": True,
        "last_line": None,
        "last_result": None,
        "results_today": {},
        "last_done": None,
        "failed_loads": [],
        "last_seen_load_id": None,
    }
    try:
        for raw in _tail_lines(folder / "poller.log", 256 * 1024):
            m = POLLER_LINE.match(raw.strip())
            if not m:
                continue
            out["last_line"] = m.group(1)
            t = TICK.search(m.group(2))
            if t:
                out["last_result"] = t.group(1)
                if m.group(1)[:10] == today.isoformat():
                    res = out["results_today"]
                    res[t.group(1)] = res.get(t.group(1), 0) + 1
                    if t.group(1) == "DONE":
                        out["last_done"] = m.group(1)
        state = json.loads((folder / "state.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {"readable": False}
    if isinstance(state, dict):
        out["failed_loads"] = [int(x) for x in state.get("failed_loads", []) if isinstance(x, int)]
        if isinstance(state.get("last_seen_load_id"), int):
            out["last_seen_load_id"] = state["last_seen_load_id"]
    return out


def read_gate(path: Path, today: date) -> Dict[str, Any]:
    try:
        state = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {"readable": False}
    day = state.get(today.isoformat(), {}) if isinstance(state, dict) else {}
    mailed = day.get("mailed", []) if isinstance(day, dict) else []
    return {"readable": True, "mailed_today": [str(x) for x in mailed if WORD.match(str(x))]}


def read_audit(path: Path) -> Dict[str, Any]:
    try:
        return {"readable": True, "mtime": _mtime(path)}
    except OSError:
        return {"readable": False}


AUDIT_TAIL_BYTES = 8 * 1024 * 1024
TABLE_NAME_OK = re.compile(r"^[A-Za-z0-9_]{1,128}$")
REGISTRY_ATTEMPTS_SQL = (
    "SELECT table_name, MAX(attempt_count) FROM dbo.ETL_FILE_REGISTRY WHERE status = 'FAILED' GROUP BY table_name"
)


def read_audit_ready(path: Path, today: date) -> Optional[List[str]]:
    """Tables whose latest audit event today is a complete, non-empty copy (status DONE, size above zero). None = cannot tell."""
    try:
        lines = _tail_lines(path, AUDIT_TAIL_BYTES)
    except OSError:
        return None
    latest: Dict[str, Any] = {}
    for line in lines:
        try:
            ev = events_mod.parse_event(json.loads(line))
        except (ValueError, events_mod._Refuse):
            continue
        if ev.ts.date() != today:
            continue
        prev = latest.get(ev.table)
        if prev is None or ev.ts >= prev.ts:
            latest[ev.table] = ev
    return sorted(t for t, ev in latest.items() if ev.status == "DONE" and (ev.size_bytes or 0) > 0)


def read_registry_attempts(env: Dict[str, str], connect: Optional[Any] = None) -> Optional[Dict[str, int]]:
    """Attempt count per table that has a FAILED file in the ETL's registry. None = not connected or the read failed."""
    text = env.get("ERIC_READ_CONN", "").strip()
    if not text:
        return None
    try:
        conn = connect(text) if connect is not None else importlib.import_module("pyodbc").connect(text, timeout=10)
        try:
            cur = conn.cursor()
            cur.execute(REGISTRY_ATTEMPTS_SQL)
            return {str(r[0]): int(r[1]) for r in cur.fetchall() if TABLE_NAME_OK.match(str(r[0]))}
        finally:
            conn.close()
    except Exception:  # the text of a database error can hold a server name: say nothing, leave the key out
        return None


HHMM = re.compile(r"^\d{2}:\d{2}$")


def _json_file(path: Path) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def read_night(folder: Path, now: datetime) -> Optional[Dict[str, Any]]:
    """The night control's state for the night that ended this morning (a new night starts at 20:00). None = no state file readable."""
    key = (now - timedelta(hours=20)).strftime("%Y-%m-%d")
    out: Dict[str, Any] = {
        "readable": True,
        "key": key,
        "switched": False,
        "restored": "",
        "gave_up": "",
        "shadow": False,
    }
    seen = False
    for shadow in (False, True):
        sfx = "_shadow" if shadow else ""
        state = _json_file(folder / f"night_state{sfx}.json")
        if state is None:
            continue
        seen = True
        entry = state.get(key)
        if not (isinstance(entry, dict) and entry.get("switched")):
            continue
        out["switched"], out["shadow"] = True, shadow
        done = _json_file(folder / f"night_restore_state{sfx}.json") or {}
        mine = done.get(key)
        if isinstance(mine, dict):
            for field in ("restored", "gave_up"):
                v = mine.get(field)
                out[field] = v if isinstance(v, str) and HHMM.match(v) else ""
        break
    return out if seen else None


def read_sftp(folder: Path, today: date) -> Dict[str, Any]:
    stamp = today.strftime("%Y%m%d")
    runs: List[Dict[str, Any]] = []
    try:
        names = []
        for p in folder.iterdir():
            m = SFTP_NAME.match(p.name)
            if m and m.group(1) == stamp:
                names.append(p)
        for p in sorted(names):
            tail = "\n".join(_tail_lines(p, 8 * 1024)[-40:])
            run: Dict[str, Any] = {"name": p.name, "mtime": _mtime(p), "completed": "Completed" in tail}
            for key in ("downloaded", "failed", "skipped"):
                run[key] = None
            for word, num in SFTP_COLON.findall(tail):
                run[word.lower()] = _int(num)
            for num, word in SFTP_WORDS.findall(tail):
                run[word.lower()] = _int(num)
            runs.append(run)
    except OSError:
        return {"readable": False}
    return {"readable": True, "runs_today": runs}


HEADER_BYTES = 64 * 1024
COLUMN_NAME = re.compile(r"^[A-Za-z0-9_ ]{1,128}$")
MAX_COLUMNS = 2000


CABOODLE_DIR = "Caboodle"  # the downloader's Caboodle folder: its table folders sit one level further down
SKIP_DIRS = ("logs", "_temp")  # the downloader's own folders; they never hold table files
MAX_FILES = 2000  # bound on file names looked at in one run


def _table_folders(root: Path) -> List[Tuple[str, Path]]:
    """Each table folder one level down, as (key prefix, folder). Caboodle's table folders get the prefix Caboodle/."""
    out: List[Tuple[str, Path]] = []
    for entry in sorted(os.scandir(str(root)), key=lambda e: e.name):
        if not entry.is_dir(follow_symlinks=False):
            continue
        if entry.name.lower() == CABOODLE_DIR.lower():
            for sub in sorted(os.scandir(entry.path), key=lambda e: e.name):
                if sub.is_dir(follow_symlinks=False):
                    out.append((CABOODLE_DIR + "/", Path(sub.path)))
        elif not entry.name.startswith("_") and entry.name.lower() not in SKIP_DIRS:
            out.append(("", Path(entry.path)))
    return out


def read_headers(folder: Path, today: date) -> Dict[str, Any]:
    """Column names from the first line of each file that arrived today, in each table folder under the root (Caboodle's too).
    Only the first line is read; nothing past it is kept. A name that does not look like a column name is not kept:
    the file is counted with names_ok false. Files directly in the root are not read."""
    out: Dict[str, Any] = {"readable": True, "files": {}}
    try:
        folders = _table_folders(folder)
    except OSError:
        return {"readable": False}
    looked = 0
    for prefix, table_dir in folders:
        try:
            names = sorted(os.listdir(str(table_dir)))
        except OSError:
            continue
        for name in names:
            m = NAME.match(name)
            if not m:
                continue
            looked += 1
            if looked > MAX_FILES:
                out["truncated"] = True
                return out
            path = table_dir / name
            try:
                if not path.is_file() or datetime.fromtimestamp(path.stat().st_mtime).date() != today:
                    continue
                with open(str(path), "rb") as fh:
                    head = fh.read(HEADER_BYTES)
            except OSError:
                continue
            first = head.split(b"\n", 1)[0].decode("utf-8-sig", errors="replace").rstrip("\r")
            cols = first.split("^") if first else []
            ok = bool(cols) and len(cols) <= MAX_COLUMNS and all(COLUMN_NAME.match(c) for c in cols)
            out["files"][prefix + m.group(1)] = {"count": len(cols), "names_ok": ok, "columns": cols if ok else []}
    return out


def collect(now: datetime, env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    env = dict(os.environ) if env is None else env
    p = {k: Path(env.get(k) or v) for k, v in DEFAULT_PATHS.items()}
    today = now.date()
    snap: Dict[str, Any] = {
        "now": now.isoformat(timespec="seconds"),
        "etl": read_etl(p["ERIC_ETL_LOG"], today),
        "lock": read_lock(p["ERIC_ETL_LOCK"]),
        "poller": read_poller(p["ERIC_POLLER_DIR"], today),
        "gate": read_gate(p["ERIC_GATE_STATE"], today),
        "audit": read_audit(p["ERIC_AUDIT_LOG"]),
        "sftp": read_sftp(p["ERIC_SFTP_LOGS"], today),
    }
    # Off unless both are set on the VM (approved 12/08). With them off, the snapshot is exactly as before.
    if env.get("ERIC_READ_HEADERS") == "1" and env.get("ERIC_INBOX_DIR"):
        snap["headers"] = read_headers(Path(env["ERIC_INBOX_DIR"]), today)
    if env.get("ERIC_READ_AUDIT_STAGES") == "1":
        ready = read_audit_ready(p["ERIC_AUDIT_LOG"], today)
        if ready is not None:
            snap["audit_ready"] = ready
    attempts = read_registry_attempts(env)
    if attempts is not None:
        snap["registry_attempts"] = attempts
    if env.get("ERIC_NIGHT_DIR", "").strip():
        night = read_night(Path(env["ERIC_NIGHT_DIR"].strip()), now)
        if night is not None:
            snap["night"] = night
    return snap


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=ROOT / "sandbox" / "pulse" / "snapshot.json")
    args = ap.parse_args(argv)
    snap = collect(datetime.now())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.out.with_name(args.out.name + ".tmp")
    tmp.write_text(json.dumps(snap, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(str(tmp), str(args.out))
    blind = [k for k, v in snap.items() if isinstance(v, dict) and v.get("readable") is False]
    print(f"snapshot written; not readable: {', '.join(blind) or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
