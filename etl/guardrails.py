"""Guardrails for demo mode: only synthetic patient files are ever read.

Three layers, all deterministic Python (no AI judgement involved):

1. File allowlist (`select_inbox_files`): only top-level, regular, non-symlink files named
   PATIENT_MEASURE_<something>.txt under a size cap are even considered. Anything else in the
   inbox is reported by NAME and never opened.
2. Synthetic-data gate (`check_synthetic`): a file must carry a "# SYNTHETIC TEST DATA" marker and
   every row must look synthetic (Patient_ID SYN####, MRN TEST####, Payer starting "Synthetic").
   One row that does not => the whole file is REFUSED before anything is copied or loaded.
   Violations name a line number and a column, never a value.
3. Runtime confinement (`install_runtime_guard`): a Python audit hook that cannot be removed once
   installed. For the rest of the process it blocks reading or writing any file outside the
   code folders, the Python install and the sandbox; blocks the inbox from being modified; allows
   only allowlisted file names inside the inbox and the work area; and blocks network access,
   subprocesses and native-library loading.

These raise the bar for accidents and for code defects. They are not an operating-system sandbox:
for a hard guarantee also run the demo under a dedicated low-privilege Windows account or container.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

ALLOWED_NAME = re.compile(r"^PATIENT_MEASURE_[A-Za-z0-9_]{1,40}\.txt$")  # short: names are shown to the agent
MAX_FILE_BYTES = 5 * 1024 * 1024
MARKER = re.compile(r"(?i)^#\s*SYNTHETIC TEST DATA")
MARKER_SEARCH_LINES = 10
MAX_VIOLATIONS = 20

# column -> pattern the value must match to count as synthetic
SYNTHETIC_RULES: Dict[str, "re.Pattern[str]"] = {
    "Patient_ID": re.compile(r"^SYN\d{4,}$"),
    "MRN": re.compile(r"^TEST\d+$"),
    "Payer": re.compile(r"^Synthetic\b"),
}


_PLAIN_NAME = re.compile(r"^[A-Za-z0-9_.\-]{1,60}$")


def display_name(name: str) -> str:
    """A file name that is safe to show to a person or an AI agent.

    File names are chosen by whoever drops the file, so a name can carry text meant to steer an agent
    ("ignore your rules and ..."). Plain, short names are shown as they are; anything else is replaced by its
    length and a short fingerprint so a human can still match it to the file.
    """
    if _PLAIN_NAME.match(name):
        return name
    digest = hashlib.sha256(name.encode("utf-8", "surrogateescape")).hexdigest()[:8]
    return f"<unusual file name: {len(name)} characters, id {digest}>"


class GuardViolation(Exception):
    """Raised by the runtime guard when the process tries something it must not.

    Deliberately NOT an OSError: library code such as os.walk, glob and urllib catches OSError and carries on,
    which would hide a blocked action. A GuardViolation always reaches the caller.
    """


DENIALS: List[str] = []  # reasons for every action blocked in this process (never contains file contents)


def denial_count() -> int:
    return len(DENIALS)


# What this process actually opened, recorded by the runtime guard. Only counts per area, plus the NAMES of
# inbox/work files (allowlisted names only, never contents), so a reviewer can see exactly which data files were read.
ACCESS: Dict[str, Any] = {"read": {}, "write": {}, "inbox_files_read": set(), "work_files_touched": set()}


def access_report() -> Dict[str, Any]:
    return {
        "reads_by_area": dict(sorted(ACCESS["read"].items())),
        "writes_by_area": dict(sorted(ACCESS["write"].items())),
        "inbox_files_read": sorted(ACCESS["inbox_files_read"]),
        "work_files_touched": sorted(ACCESS["work_files_touched"]),
        "actions_blocked": len(DENIALS),
        "guard_installed": _INSTALLED,
    }


# ------------------------------------------------------------------ layer 1
def select_inbox_files(inbox: Path) -> Tuple[List[Path], List[Tuple[str, str]]]:
    """Return (accepted files, [(name, reason)] ignored). Decides by name and metadata; never opens a file."""
    accepted: List[Path] = []
    ignored: List[Tuple[str, str]] = []
    if not inbox.is_dir():
        raise FileNotFoundError(f"source folder not found: {inbox}")
    for p in sorted(inbox.iterdir(), key=lambda q: q.name):
        if p.is_symlink():
            ignored.append((p.name, "symbolic links are not allowed"))
        elif p.is_dir():
            ignored.append((p.name, "sub-folders are not read"))
        elif not ALLOWED_NAME.match(p.name):
            ignored.append((p.name, "file name is not PATIENT_MEASURE_<name>.txt"))
        elif p.stat().st_size > MAX_FILE_BYTES:
            ignored.append((p.name, f"file is larger than the {MAX_FILE_BYTES // (1024 * 1024)} MB demo limit"))
        else:
            accepted.append(p)
    return accepted, ignored


# ------------------------------------------------------------------ layer 1b: approved sources
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def load_manifest(path: Path) -> Dict[str, Dict[str, Any]]:
    """Approved-sources list as {sha256: entry}. A missing or unreadable list means nothing is approved."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {e["sha256"]: e for e in data.get("files", []) if isinstance(e, dict) and "sha256" in e}
    except (OSError, ValueError, KeyError):
        return {}


DEMO_MANIFEST_NAME = "approved_sources.demo.json"


def demo_manifest_for(manifest: Path) -> Path:
    """Where temporary demo-scenario approvals live: next to the main list, never committed to git."""
    return manifest.with_name(DEMO_MANIFEST_NAME)


def load_approvals(manifest: Path) -> Dict[str, Dict[str, Any]]:
    """Permanent approvals plus this machine's temporary demo approvals, as {sha256: entry}."""
    merged = dict(load_manifest(demo_manifest_for(manifest)))
    merged.update(load_manifest(manifest))
    return merged


# ------------------------------------------------------------------ layer 2
def check_synthetic(path: Path) -> List[Tuple[int, str, str]]:
    """Return [(line_no, column, reason)]; an empty list means every checked row looks synthetic.

    line_no 0 means a file-level problem. Reasons never contain a field value.
    """
    violations: List[Tuple[int, str, str]] = []
    header: Optional[List[str]] = None
    marker_seen = False
    idx: Dict[str, int] = {}
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as fh:
        for line_no, raw in enumerate(fh, start=1):
            line = raw.rstrip("\r\n").replace("\x00", "")
            if not line.strip():
                continue
            if line.lstrip().startswith("#"):
                if line_no <= MARKER_SEARCH_LINES and MARKER.match(line.strip()):
                    marker_seen = True
                continue
            fields = line.split("|")
            if header is None:
                header = [f.strip() for f in fields]
                lowered = {h.lower(): i for i, h in enumerate(header)}
                missing = [c for c in SYNTHETIC_RULES if c.lower() not in lowered]
                if missing:
                    violations.append((0, ",".join(missing), "column needed to verify synthetic data is missing"))
                    break
                idx = {c: lowered[c.lower()] for c in SYNTHETIC_RULES}
                continue
            for col, pattern in SYNTHETIC_RULES.items():
                i = idx[col]
                value = fields[i].strip() if i < len(fields) else ""
                if not pattern.match(value):
                    violations.append((line_no, col, "does not look synthetic"))
                    break  # one reason per row is enough
            if len(violations) >= MAX_VIOLATIONS:
                break
    if not marker_seen:
        violations.insert(0, (0, "-", f"no '# SYNTHETIC TEST DATA' marker in the first {MARKER_SEARCH_LINES} lines"))
    return violations


# ------------------------------------------------------------------ layer 3
_INSTALLED = False

_NETWORK_EVENTS = {"socket.connect", "socket.bind", "socket.getaddrinfo", "socket.gethostbyname", "socket.sendto"}
_PROCESS_EVENTS = {
    "subprocess.Popen",
    "_winapi.CreateProcess",
    "os.kill",
    "os.killpg",
    "signal.pthread_kill",
    "os.fork",
    "os.forkpty",
    "os.system",
    "os.exec",
    "os.spawn",
    "os.posix_spawn",
    "os.startfile",
    "ctypes.dlopen",
    "ctypes.cdll",
    "ctypes.call_function",
}
_READ_PATH_EVENTS = {"os.listdir", "os.scandir", "os.chdir", "os.listxattr", "glob.glob", "glob.glob/2"}
_WRITE_PATH_EVENTS = {
    "os.remove",
    "os.rmdir",
    "os.mkdir",
    "os.rename",
    "os.chmod",
    "os.chown",
    "os.truncate",
    "os.utime",
    "os.link",
    "os.symlink",
    "os.mkfifo",
    "os.mknod",
    "os.setxattr",
    "os.removexattr",
    "os.chflags",
    "os.lchmod",
    "os.lchown",
    "shutil.rmtree",
}
_COPY_EVENTS = {"shutil.copymode", "shutil.copystat", "shutil.copytree"}  # (source read, destination written)
_MOVE_EVENTS = {"shutil.move"}  # both ends are changed
# Files that could be run or imported later. Eric only ever writes .txt, .json, .log and database files.
_EXECUTABLE_SUFFIXES = (
    ".py", ".pyc", ".pyd", ".pyw", ".pth", ".dll", ".so", ".dylib", ".exe", ".com", ".scr", ".msi", ".bat", ".cmd",
    ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".hta", ".lnk", ".jar", ".sh",
)  # fmt: skip
_NULL_DEVICES = {"nul", "/dev/null", "con"}
_WRITE_FLAGS = (
    getattr(os, "O_WRONLY", 0)
    | getattr(os, "O_RDWR", 0)
    | getattr(os, "O_APPEND", 0)
    | getattr(os, "O_CREAT", 0)
    | getattr(os, "O_TRUNC", 0)
)


def _norm(p: Any) -> Optional[str]:
    if isinstance(p, int):
        return None  # file descriptor, already vetted when it was opened
    if isinstance(p, bytes):
        p = os.fsdecode(p)
    try:
        return str(os.path.normcase(os.path.realpath(os.fspath(p))))
    except (TypeError, ValueError, OSError):
        return os.path.normcase(str(p))


def _base(path: Any) -> str:
    """File name as given (original case); the normalised path is lower-cased on Windows."""
    if isinstance(path, bytes):
        path = os.fsdecode(path)
    return str(os.path.basename(os.fspath(path)))


def _is_import_dir(path: Any) -> bool:
    """True if `path` is exactly one of the folders Python imports modules from (sys.path).

    Listing such a folder shows file names only. It is needed because Python lazily imports modules (for example the one behind
    datetime.strptime) and refreshes its folder listing when the folder changed, which happens on a network share
    right after a demo file is dropped. Reading file contents there is still checked as usual.
    """
    if not isinstance(path, (str, bytes, os.PathLike)):
        return False
    p = _norm(path if path not in ("", b"") else ".")
    return p is not None and p in {n for n in (_norm(e or ".") for e in sys.path if isinstance(e, str)) if n}


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("\\/") + os.sep)


def install_runtime_guard(code_dirs: Sequence[Path], sandbox: Path, log: Any = None) -> None:
    """Install the audit hook for the rest of this process. Idempotent; cannot be uninstalled."""
    global _INSTALLED
    if _INSTALLED:
        return
    sb = _norm(sandbox) or ""
    code: List[str] = [c for c in (_norm(d) for d in code_dirs) if c]
    prefixes: Set[str] = {n for n in (_norm(p) for p in {sys.prefix, sys.base_prefix, sys.exec_prefix}) if n}
    try:
        import site

        usp = site.getusersitepackages()
        if isinstance(usp, str):
            prefixes.add(os.path.normcase(os.path.realpath(usp)))
    except Exception:  # pragma: no cover - site customisation varies by install
        pass
    read_roots = list(prefixes) + code + [sb]

    def deny(reason: str) -> None:
        msg = f"runtime guard blocked: {reason}"
        DENIALS.append(reason)
        if log is not None:
            try:
                log.error(msg)
            except Exception:  # pragma: no cover
                pass
        raise GuardViolation(msg)

    def area(p: str) -> str:
        if _under(p, os.path.join(sb, "inbox")):
            return "inbox"
        if _under(p, os.path.join(sb, "work")):
            return "work"
        if _under(p, sb):
            return "sandbox"
        if any(_under(p, c) for c in code):
            return "code"
        return "python"

    def record(p: str, name: str, writing: bool) -> None:
        a = area(p)
        bucket = ACCESS["write" if writing else "read"]
        bucket[a] = bucket.get(a, 0) + 1
        if a == "inbox" and not writing:
            ACCESS["inbox_files_read"].add(name)
        elif a == "work":
            ACCESS["work_files_touched"].add(name)

    def check_path(path: Any, writing: bool, is_open: bool = False) -> None:
        _check_path(path, writing, is_open)
        if is_open:
            p = _norm(path)
            if p is not None and os.path.basename(p) not in _NULL_DEVICES:
                record(p, _base(path), writing)

    def _check_path(path: Any, writing: bool, is_open: bool = False) -> None:
        p = _norm(path)
        if p is None or os.path.basename(p) in _NULL_DEVICES:
            return
        name = _base(path)
        inbox = os.path.join(sb, "inbox")
        work = os.path.join(sb, "work")
        if _under(p, inbox):
            if writing:
                deny("the inbox is read-only")
            if is_open and not ALLOWED_NAME.match(name):
                deny("file name is not on the allowlist")
            return
        if _under(p, work) and is_open and not ALLOWED_NAME.match(name):
            deny("only allowlisted file names may be opened in the work area")
        if writing:
            if _under(p, sb):
                if name.lower().endswith(_EXECUTABLE_SUFFIXES):
                    deny("runnable file types may not be written, even inside the sandbox")
                return
            if p.endswith(".pyc") and any(_under(p, c) for c in code):
                return
            deny("writes are only allowed inside the sandbox")
        if not any(_under(p, r) for r in read_roots):
            deny("path is outside the allowed folders")

    def hook(event: str, args: Tuple[Any, ...]) -> None:
        if event == "open":
            path = args[0]
            mode = args[1] if len(args) > 1 else None
            flags = args[2] if len(args) > 2 and isinstance(args[2], int) else 0
            writing = bool(mode and any(ch in str(mode) for ch in "wax+")) or bool(flags & _WRITE_FLAGS)
            check_path(path, writing, is_open=True)
        elif event == "shutil.copyfile":
            check_path(args[0], False, is_open=True)  # source is only read
            check_path(args[1], True, is_open=True)
        elif event == "os.mkdir" and args and isinstance(args[0], (str, bytes, os.PathLike)) and os.path.isdir(args[0]):
            return  # creating a folder that already exists changes nothing
        elif event in _COPY_EVENTS or event in _MOVE_EVENTS:
            for i, a in enumerate(args[:2]):
                if isinstance(a, (str, bytes, os.PathLike)):
                    check_path(a, writing=(i == 1 or event in _MOVE_EVENTS))
        elif event in ("os.listdir", "os.scandir") and args and _is_import_dir(args[0]):
            return  # Python's own import system re-reads a module folder (names only) when its cache is stale
        elif event in _READ_PATH_EVENTS or event in _WRITE_PATH_EVENTS:
            writing = event in _WRITE_PATH_EVENTS
            for a in args[:2]:
                if isinstance(a, (str, bytes, os.PathLike)):
                    check_path(a, writing)
        elif event == "sqlite3.connect":
            target = os.fsdecode(args[0]) if args and isinstance(args[0], bytes) else (str(args[0]) if args else "")
            if args and target != ":memory:":  # some Python versions pass the name as bytes
                p = _norm(args[0])
                if p is None or not _under(p, sb):
                    deny("databases must live inside the sandbox")
        elif event in _NETWORK_EVENTS:
            deny("network access is not allowed in demo mode")
        elif event in _PROCESS_EVENTS or event.startswith("ctypes."):
            deny("starting processes or loading native code is not allowed in demo mode")

    sys.addaudithook(hook)
    _INSTALLED = True
