"""Daily row counts, counts only: SFTP files -> ETL registry -> ETL audit -> PROD table.

Pure logic. Nothing here opens a database connection, sends mail or prints a key; tools/rowcount_db.py reads the
database and tools/run_row_counts.py ties it together.

Rules, taken from the ETL (Data_Sources/EPIC/ETL_PROJECT/scripts/etl_pipeline_v2.py) and from table_recon.py:
- A file's rows are its non-blank data rows. The ETL always skips the first line. Tab files are read as CSV with a tab
  delimiter (a quoted field with a line break is one row); pipe files are read line by line. NUL bytes are stripped first.
- The registry and the audit each keep a SUCCESS source_rows per file. The latest SUCCESS wins. "_partNN" rows fold
  into their parent file.
- PROD is merged and de-duplicated, so its count is the ETL's logged final_rows, not the SFTP row total. Each link is
  therefore compared with its own counterpart, and a difference anywhere shows where the rows went.
"""

from __future__ import annotations

import csv
import itertools
import json
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

NAME_RE = re.compile(r"^[A-Za-z0-9_]{1,128}$")
SUCCESS = "SUCCESS"
FAILED = "FAILED"
PART_RE = re.compile(r"^(.*)_part\d+(\.[^.]+)$")
FILE_ENCODING = (
    "latin-1"  # the ETL's FILE_ENCODING default; latin-1 never fails to decode, and counts need no more than that
)

# result states
OK = "OK"
MISMATCH = "MISMATCH"
NOT_FINAL = "NOT FINAL"
ERROR = "ERROR"

# SFTP file states
COUNTED = "counted"
WRITING = "writing"
NEW = "new"
UNREADABLE = "unreadable"


@dataclass(frozen=True)
class TableSpec:
    token: str  # file token: MDN__<token>__ and MDN_FULL__<token>__ folders and file names
    prod_table: str  # the table the ETL merges into
    key: Tuple[str, ...]  # key column names, used only to recognise the header line; empty = header not checked


# Left out for now (last loaded long ago, so they will not match): CLARITY_DEP_2 (last 2026-11-11); CLARITY_TDL_TRAN (last 2026-08-19); dbo.PLAN_GRP_BEN_PLAN (last 2026-06-09); HSP_ACCOUNT (last 2026-06-09); ZC_OTHER_COMMUNIC (last 2026-11-11).
EXCLUDED = ("CLARITY_DEP_2", "CLARITY_TDL_TRAN", "dbo.PLAN_GRP_BEN_PLAN", "HSP_ACCOUNT", "ZC_OTHER_COMMUNIC")

TABLES: Tuple[TableSpec, ...] = (
    TableSpec("ACCOUNT", "ACCOUNT", ()),
    TableSpec("ALERT", "ALERT", ()),
    TableSpec("ALT_COM_ACTION", "ALT_COM_ACTION", ()),
    TableSpec("ALT_HISTORY", "ALT_HISTORY", ()),
    TableSpec("ALT_HISTORY_2", "ALT_HISTORY_2", ()),
    TableSpec("APPT_COMPLETE_STAT", "APPT_COMPLETE_STAT", ()),
    TableSpec("ARPB_AGING_HISTORY", "ARPB_AGING_HISTORY", ()),
    TableSpec("ARPB_VISITS", "ARPB_VISITS", ()),
    TableSpec("AVAILABILITY", "AVAILABILITY", ()),
    TableSpec("BDC_INFO", "BDC_INFO", ()),
    TableSpec("BILL_AREA", "BILL_AREA", ()),
    TableSpec("CHG_REVIEW_DX", "CHG_REVIEW_DX", ("TAR_ID", "LINE")),
    TableSpec("CHG_REVIEW_MODS", "CHG_REVIEW_MODS", ("TAR_ID", "LINE_COUNT", "MOD_LINE_COUNT")),
    TableSpec("CLARITY_CARRIER", "CLARITY_CARRIER", ()),
    TableSpec("CLARITY_COMPONENT", "CLARITY_COMPONENT", ("COMPONENT_ID",)),
    TableSpec("CLARITY_EAP_2", "CLARITY_EAP_2", ()),
    TableSpec("CLARITY_EDG", "CLARITY_EDG", ("DX_ID",)),
    TableSpec("CLARITY_EPG", "CLARITY_EPG", ()),
    TableSpec("CLARITY_EPM", "CLARITY_EPM", ("PAYOR_ID",)),
    TableSpec("CLARITY_EPP", "CLARITY_EPP", ()),
    TableSpec("CLARITY_EPP_2", "CLARITY_EPP_2", ()),
    TableSpec("CLARITY_FC", "CLARITY_FC", ()),
    TableSpec("CLARITY_HM_TOPIC", "CLARITY_HM_TOPIC", ()),
    TableSpec("CLARITY_IMMUNZATN", "CLARITY_IMMUNZATN", ()),
    TableSpec("CLARITY_LLB", "CLARITY_LLB", ()),
    TableSpec("CLARITY_LOB", "CLARITY_LOB", ()),
    TableSpec("CLARITY_LWS", "CLARITY_LWS", ()),
    TableSpec("CLARITY_POS", "CLARITY_POS", ()),
    TableSpec("CLARITY_PRC", "CLARITY_PRC", ("PRC_ID",)),
    TableSpec("CLARITY_RMC", "CLARITY_RMC", ()),
    TableSpec("CLARITY_SA", "CLARITY_SA", ()),
    TableSpec("CL_LGL_NOADD_SING", "CL_LGL_NOADD_SING", ()),
    TableSpec("CL_LGL_OVRTME_SING", "CL_LGL_OVRTME_SING", ()),
    TableSpec("CL_UB_REV_CODE", "CL_UB_REV_CODE", ()),
    TableSpec("COVERAGE", "COVERAGE", ("COVERAGE_ID",)),
    TableSpec("COVERAGE_2", "COVERAGE_2", ()),
    TableSpec("COVERAGE_MEMBER_LIST", "COVERAGE_MEMBER_LIST", ()),
    TableSpec("COVERAGE_MEM_LIST_REPL", "COVERAGE_MEM_LIST_REPL", ()),
    TableSpec("EDP_PROC_CAT_INFO", "EDP_PROC_CAT_INFO", ()),
    TableSpec("ED_PAT_STATUS", "ED_PAT_STATUS", ("INPATIENT_DATA_ID", "LINE")),
    TableSpec("EOW_RESULTNOTE_ORD", "EOW_RESULTNOTE_ORD", ()),
    TableSpec("FIN_DIV", "FIN_DIV", ()),
    TableSpec("FIN_SUBDIV", "FIN_SUBDIV", ()),
    TableSpec("F_SCHED_APPT_STATS", "F_SCHED_APPT_STATS", ()),
    TableSpec("HNO_INFO", "HNO_INFO", ("NOTE_ID",)),
    TableSpec("HNO_NOTE_TEXT", "HNO_NOTE_TEXT", ("NOTE_CSN_ID", "LINE")),
    TableSpec("HSP_ACCT_CLAR_SWAP", "HSP_ACCT_CLAR_SWAP", ()),
    TableSpec("IB_MESSAGES", "IB_MESSAGES", ()),
    TableSpec("IB_MSSG_STAT_AUDIT", "IB_MSSG_STAT_AUDIT", ()),
    TableSpec("IB_NOTES", "IB_NOTES", ()),
    TableSpec("IB_RECEIVER", "IB_RECEIVER", ()),
    TableSpec("IB_RSLTS_MSSG_ORDS", "IB_RSLTS_MSSG_ORDS", ()),
    TableSpec("IB_RTF_NOTES", "IB_RTF_NOTES", ()),
    TableSpec("IDENTITY_ID", "IDENTITY_ID", ()),
    TableSpec("IDENTITY_ID_TYPE", "IDENTITY_ID_TYPE", ()),
    TableSpec("IMMUNE", "IMMUNE", ()),
    TableSpec("IP_FLWSHT_MEAS", "IP_FLWSHT_MEAS", ()),
    TableSpec("IP_FLWSHT_REC", "IP_FLWSHT_REC", ()),
    TableSpec("ARPB_TRANSACTIONS", "MDN_ARPB_TRANSACTIONS", ("TX_ID",)),
    TableSpec("CLARITY_DEP", "MDN_CLARITY_DEP", ("DEPARTMENT_ID",)),
    TableSpec("CLARITY_EAP", "MDN_CLARITY_EAP", ("PROC_ID",)),
    TableSpec("CLARITY_EMP", "MDN_CLARITY_EMP", ("USER_ID",)),
    TableSpec("CLARITY_LOC", "MDN_CLARITY_LOC", ("LOC_ID",)),
    TableSpec("CLARITY_SER", "MDN_CLARITY_SER", ("PROV_ID",)),
    TableSpec("F_SCHED_APPT", "MDN_F_SCHED_APPT", ()),
    TableSpec("HSP_ACCOUNT", "MDN_HSP_ACCOUNT", ()),
    TableSpec("ORDER_PROC", "MDN_ORDER_PROC", ("ORDER_PROC_ID",)),
    TableSpec("PATIENT", "MDN_PATIENT", ("PAT_ID",)),
    TableSpec("PAT_ENC", "MDN_PAT_ENC", ("PAT_ENC_CSN_ID",)),
    TableSpec("MYC_MESG", "MYC_MESG", ()),
    TableSpec("MYC_MESG_RTF_TEXT", "MYC_MESG_RTF_TEXT", ()),
    TableSpec("ORDER_INSTANTIATED", "ORDER_INSTANTIATED", ()),
    TableSpec("ORDER_MED", "ORDER_MED", ()),
    TableSpec("ORDER_PROC_2", "ORDER_PROC_2", ()),
    TableSpec("ORDER_RESULTS", "ORDER_RESULTS", ("ORDER_PROC_ID", "ORD_DATE_REAL", "LINE")),
    TableSpec("OTHER_COMMUNCTN", "OTHER_COMMUNCTN", ()),
    TableSpec("PATIENT_3", "PATIENT_3", ()),
    TableSpec("PATIENT_4", "PATIENT_4", ()),
    TableSpec("PAT_ACCT_CVG", "PAT_ACCT_CVG", ()),
    TableSpec("PAT_CVG_FILE_ORDER", "PAT_CVG_FILE_ORDER", ()),
    TableSpec("PAT_ENC_DX", "PAT_ENC_DX", ("PAT_ENC_CSN_ID", "LINE")),
    TableSpec("PAT_INIT_CANC", "PAT_INIT_CANC", ()),
    TableSpec("PLAN_GRP_BEN_PLAN", "PLAN_GRP_BEN_PLAN", ()),
    TableSpec("PLAN_GRP_OT", "PLAN_GRP_OT", ()),
    TableSpec("PRE_AR_CHG", "PRE_AR_CHG", ("TAR_ID", "CHARGE_LINE")),
    TableSpec("PRE_AR_CHG_2", "PRE_AR_CHG_2", ("TAR_ID", "CHARGE_LINE")),
    TableSpec("PRE_AR_CODE_ASST_POT_DX", "PRE_AR_CODE_ASST_POT_DX", ()),
    TableSpec("PRE_AR_CODE_ASST_POT_PX", "PRE_AR_CODE_ASST_POT_PX", ()),
    TableSpec("PROV_INIT_CANC", "PROV_INIT_CANC", ()),
    TableSpec("REFERRAL", "REFERRAL", ()),
    TableSpec("REFERRAL_DX", "REFERRAL_DX", ()),
    TableSpec("REFERRAL_SOURCE", "REFERRAL_SOURCE", ()),
    TableSpec("ROSTER_PERIOD", "ROSTER_PERIOD", ()),
    TableSpec("SCHED_ORDERS_WQ_ITEMS", "SCHED_ORDERS_WQ_ITEMS", ()),
    TableSpec("SERVICE_AREA_ID", "SERVICE_AREA_ID", ()),
    TableSpec("ZC_ACCOUNT_TYPE", "ZC_ACCOUNT_TYPE", ()),
    TableSpec("ZC_ACCT_BASECLS_HA", "ZC_ACCT_BASECLS_HA", ()),
    TableSpec("ZC_ADJUSTMENT_CAT", "ZC_ADJUSTMENT_CAT", ()),
    TableSpec("ZC_ALRT_SP_OVR_RSN", "ZC_ALRT_SP_OVR_RSN", ()),
    TableSpec("ZC_APPT_BLOCK", "ZC_APPT_BLOCK", ()),
    TableSpec("ZC_APPT_CONF_STAT", "ZC_APPT_CONF_STAT", ()),
    TableSpec("ZC_APPT_STATUS", "ZC_APPT_STATUS", ()),
    TableSpec("ZC_BILLING_CAT", "ZC_BILLING_CAT", ()),
    TableSpec("ZC_BPA_DISPLAY_MODE", "ZC_BPA_DISPLAY_MODE", ()),
    TableSpec("ZC_CANCEL_REASON", "ZC_CANCEL_REASON", ()),
    TableSpec("ZC_CENTER", "ZC_CENTER", ()),
    TableSpec("ZC_DEBIT_OR_CREDIT", "ZC_DEBIT_OR_CREDIT", ()),
    TableSpec("ZC_DEP_SPECIALTY", "ZC_DEP_SPECIALTY", ()),
    TableSpec("ZC_DISP_ENC_TYPE", "ZC_DISP_ENC_TYPE", ()),
    TableSpec("ZC_ECHKIN_STEP_STAT", "ZC_ECHKIN_STEP_STAT", ()),
    TableSpec("ZC_ED_PAT_STATUS", "ZC_ED_PAT_STATUS", ()),
    TableSpec("ZC_ES_AUDIT_ACTION", "ZC_ES_AUDIT_ACTION", ()),
    TableSpec("ZC_ES_AUDIT_FROM", "ZC_ES_AUDIT_FROM", ()),
    TableSpec("ZC_FINANCIAL_CLASS", "ZC_FINANCIAL_CLASS", ()),
    TableSpec("ZC_FIN_CLASS", "ZC_FIN_CLASS", ()),
    TableSpec("ZC_HELD_REASON", "ZC_HELD_REASON", ()),
    TableSpec("ZC_HMT_DUE_STATUS", "ZC_HMT_DUE_STATUS", ()),
    TableSpec("ZC_IMPORTANCE_LVL", "ZC_IMPORTANCE_LVL", ()),
    TableSpec("ZC_LAB_STATUS", "ZC_LAB_STATUS", ()),
    TableSpec("ZC_LANGUAGE", "ZC_LANGUAGE", ()),
    TableSpec("ZC_LGL_ACTION", "ZC_LGL_ACTION", ()),
    TableSpec("ZC_MSG_TYPE", "ZC_MSG_TYPE", ()),
    TableSpec("ZC_MYCHART_STATUS", "ZC_MYCHART_STATUS", ()),
    TableSpec("ZC_ORDER_STATUS", "ZC_ORDER_STATUS", ()),
    TableSpec("ZC_ORDER_TYPE", "ZC_ORDER_TYPE", ()),
    TableSpec("ZC_PHONE_REM_STAT", "ZC_PHONE_REM_STAT", ()),
    TableSpec("ZC_POS_TYPE", "ZC_POS_TYPE", ()),
    TableSpec("ZC_PROCEDURE_TYPE", "ZC_PROCEDURE_TYPE", ()),
    TableSpec("ZC_PROD_TYPE", "ZC_PROD_TYPE", ()),
    TableSpec("ZC_RECIPIENT", "ZC_RECIPIENT", ()),
    TableSpec("ZC_RFL_STATUS", "ZC_RFL_STATUS", ()),
    TableSpec("ZC_ROSTER_IDENTIFIER", "ZC_ROSTER_IDENTIFIER", ()),
    TableSpec("ZC_SELF_INS", "ZC_SELF_INS", ()),
    TableSpec("ZC_SEX", "ZC_SEX", ()),
    TableSpec("ZC_SPECIALTY", "ZC_SPECIALTY", ()),
    TableSpec("ZC_SPECIAL_PROC_TY", "ZC_SPECIAL_PROC_TY", ()),
    TableSpec("ZC_STATE", "ZC_STATE", ()),
    TableSpec("ZC_STATUS", "ZC_STATUS", ()),
    TableSpec("ZC_TRAN_TYPE", "ZC_TRAN_TYPE", ()),
    TableSpec("ZC_UNAVAIL_REASON", "ZC_UNAVAIL_REASON", ()),
    TableSpec("ZC_USER_PLATFORM", "ZC_USER_PLATFORM", ()),
    TableSpec("ZC_WAS_FILTERED", "ZC_WAS_FILTERED", ()),
)


def valid_tables(specs: Sequence[TableSpec] = TABLES) -> List[str]:
    """Plain problem lines for the table list: names must be safe to build SQL from, and tokens must be unique."""
    problems = []
    seen: Set[str] = set()
    for s in specs:
        if not NAME_RE.match(s.token) or not NAME_RE.match(s.prod_table):
            problems.append(f"bad name in table list: {s.token}")
        if s.token in seen:
            problems.append(f"duplicate table token: {s.token}")
        seen.add(s.token)
        if not all(NAME_RE.match(k) for k in s.key):  # an empty key is allowed: the header is then not checked
            problems.append(f"bad key column in table list: {s.token}")
    return problems


def like_pattern(token: str) -> str:
    """LIKE pattern (with ESCAPE '\\') that matches a file name holding __<token>__. The token is checked first."""
    if not NAME_RE.match(token):
        raise ValueError("table token has characters that are not allowed")
    return "%" + "\\_\\_" + token.replace("_", "\\_") + "\\_\\_%"


# ---------------------------------------------------------------- counting a file


@dataclass(frozen=True)
class Count:
    rows: int
    header_ok: bool


def count_lines(lines: Iterable[str], key: Sequence[str]) -> Count:
    """Rows of one file, the ETL's way. The first line is the header; header_ok says whether it names the key columns."""
    it = iter(lines)
    first = next(it, "")
    tab = "\t" in first
    sep = "\t" if tab else "|"
    header = [h.strip() for h in first.rstrip("\r\n").split(sep)]
    header_ok = (not key) or all(
        k in header for k in key
    )  # no key known for the table: nothing to check the header against
    if tab:
        reader = csv.reader((ln.replace("\x00", "") for ln in itertools.chain([first], it)), delimiter="\t")
        next(reader, None)  # the header
        rows = sum(1 for row in reader if row and any(c.strip() for c in row))
    else:
        rows = sum(1 for ln in it if ln.strip())
    return Count(rows, header_ok)


def count_file(path: Path, key: Sequence[str]) -> Count:
    with open(path, "r", encoding=FILE_ENCODING, newline="") as fh:
        return count_lines(fh, key)


class CountCache:
    """Per-file counts, kept between runs. A file is counted again only when its name, size, modified time or key changes."""

    def __init__(self, path: Optional[Path]) -> None:
        self.path = path
        self.items: Dict[str, Dict[str, object]] = {}
        if path is not None and path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self.items = {str(k): v for k, v in data.items() if isinstance(v, dict)}
            except (OSError, ValueError):
                self.items = {}  # a damaged cache is rebuilt, never trusted

    def get(self, path: Path, size: int, mtime: float, key: Sequence[str]) -> Optional[Count]:
        e = self.items.get(str(path))
        if not e or e.get("size") != size or e.get("mtime") != mtime or e.get("key") != ",".join(key):
            return None
        rows, header_ok = e.get("rows"), e.get("header_ok")
        if not isinstance(rows, int) or not isinstance(header_ok, bool):
            return None
        return Count(rows, header_ok)

    def put(self, path: Path, size: int, mtime: float, key: Sequence[str], c: Count) -> None:
        self.items[str(path)] = {
            "size": size,
            "mtime": mtime,
            "key": ",".join(key),
            "rows": c.rows,
            "header_ok": c.header_ok,
        }

    def save(self, keep: Optional[Iterable[Path]] = None) -> None:
        """Write the cache. With keep, entries for files no longer listed are dropped; without it, nothing is dropped
        (used between passes, so a run cut short by the stop time keeps what it counted)."""
        if self.path is None:
            return
        if keep is not None:
            live = {str(p) for p in keep}
            self.items = {k: v for k, v in self.items.items() if k in live}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.items, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.path)


@dataclass(frozen=True)
class SftpFile:
    name: str
    location: str  # "current" or "old" (the "Old files" folder)
    rows: Optional[int]
    header_ok: bool
    state: str  # COUNTED, WRITING, NEW (not in the registry yet, arrived recently), UNREADABLE
    arrived: datetime
    error: str = ""  # for an UNREADABLE file: the kind of error only, e.g. PermissionError (never a path or message)


def list_sftp(root: Path, token: str) -> List[Tuple[Path, str]]:
    """Files for one table in the two folders the ETL reads, plus their "Old files" subfolders. A name is listed once."""
    found: Dict[str, Tuple[Path, str]] = {}
    for folder in (f"MDN__{token}", f"MDN_FULL__{token}"):
        base = root / folder
        if not base.is_dir():
            continue
        for loc, d in (("current", base), ("old", base / "Old files")):
            if not d.is_dir():
                continue
            for p in sorted(d.iterdir()):
                if p.is_file() and p.name.lower().endswith(".txt") and f"__{token}__" in p.name:
                    if p.name not in found or loc == "current":
                        found[p.name] = (p, loc)
    return [found[k] for k in sorted(found)]


def folder_visible(root: Path, token: str) -> bool:
    """True when at least one of the two folders the ETL reads can be opened from this machine. A folder that cannot be
    opened is not the same as a folder with no files: its registry files must not be reported as missing."""
    return any((root / folder).is_dir() for folder in (f"MDN__{token}", f"MDN_FULL__{token}"))


def read_error_name(e: Exception) -> str:
    """The kind of error, for the reason text. The system message is left out: it can hold a share path."""
    name = "csv.Error" if isinstance(e, csv.Error) else type(e).__name__
    code = getattr(e, "winerror", None)
    return f"{name} {code}" if code is not None else name


def sftp_snapshot(
    root: Path,
    spec: TableSpec,
    cache: CountCache,
    now: datetime,
    writing_minutes: int,
    registered: Set[str],
    grace_minutes: int,
) -> List[SftpFile]:
    if not folder_visible(root, spec.token):
        raise OSError(f"no SFTP folder for {spec.token} can be opened from this machine")
    out: List[SftpFile] = []
    for path, loc in list_sftp(root, spec.token):
        try:
            st = path.stat()
        except OSError as e:
            out.append(SftpFile(path.name, loc, None, False, UNREADABLE, now, read_error_name(e)))
            continue
        arrived = datetime.fromtimestamp(st.st_mtime)
        if now - arrived < timedelta(minutes=writing_minutes):
            out.append(SftpFile(path.name, loc, None, False, WRITING, arrived))
            continue
        c = cache.get(path, st.st_size, st.st_mtime, spec.key)
        if c is None:
            try:
                c = count_file(path, spec.key)
            except (OSError, csv.Error) as e:
                out.append(SftpFile(path.name, loc, None, False, UNREADABLE, arrived, read_error_name(e)))
                continue
            cache.put(path, st.st_size, st.st_mtime, spec.key, c)
        state = COUNTED
        if path.name not in registered and now - arrived < timedelta(minutes=grace_minutes):
            state = NEW
        out.append(SftpFile(path.name, loc, c.rows, c.header_ok, state, arrived))
    return out


# ---------------------------------------------------------------- the registry and the audit


@dataclass(frozen=True)
class LoadRow:
    row_id: int
    file_name: str
    status: str
    source_rows: Optional[int]
    final_rows: Optional[int]
    stamp: datetime  # last_updated (registry) or processed_at (audit)


@dataclass(frozen=True)
class FileLoad:
    name: str
    status: str  # SUCCESS when a SUCCESS row exists, else the latest row's status
    source_rows: Optional[int]
    final_rows: Optional[int]


def _latest(name: str, rows: List[LoadRow]) -> FileLoad:
    ok = [r for r in rows if r.status == SUCCESS]
    r = ok[-1] if ok else rows[-1]
    return FileLoad(name, SUCCESS if ok else r.status, r.source_rows, r.final_rows)


def fold(rows: Iterable[LoadRow]) -> Dict[str, FileLoad]:
    """One entry per file: the latest SUCCESS, or the latest row when none succeeded. "_partNN" rows fold into the parent."""
    ordered = sorted(rows, key=lambda r: (r.stamp, r.row_id))
    whole: Dict[str, List[LoadRow]] = {}
    parts: Dict[str, List[LoadRow]] = {}
    for r in ordered:
        m = PART_RE.match(r.file_name)
        if m:
            parts.setdefault(m.group(1) + m.group(2), []).append(r)
        else:
            whole.setdefault(r.file_name, []).append(r)
    out = {name: _latest(name, rs) for name, rs in whole.items()}
    for parent, rs in parts.items():
        ok = [r for r in rs if r.status == SUCCESS]
        if ok:
            total = sum(r.source_rows or 0 for r in ok)
            out[parent] = FileLoad(parent, SUCCESS, total, ok[-1].final_rows)
        elif parent not in out:
            out[parent] = _latest(parent, rs)
    return out


def in_flight(rows: Iterable[LoadRow]) -> bool:
    """A load is running or waiting: any registry row that is neither SUCCESS nor FAILED."""
    return any(r.status not in (SUCCESS, FAILED) for r in rows)


def last_final(rows: Iterable[LoadRow]) -> Optional[int]:
    """The ETL's logged table total: final_rows of the latest SUCCESS row."""
    ok = sorted((r for r in rows if r.status == SUCCESS), key=lambda r: (r.stamp, r.row_id))
    return ok[-1].final_rows if ok else None


# ---------------------------------------------------------------- the verdict per table


@dataclass(frozen=True)
class TableResult:
    token: str
    prod_table: str
    status: str
    reasons: Tuple[str, ...]
    sftp_files: int
    sftp_rows: int
    registry_source: int
    audit_source: int
    registry_final: Optional[int]
    prod_rows: Optional[int]
    key_source: str = ""  # where the header's key columns came from: PROD primary key, the recon list, or none


def _fmt(n: Optional[int]) -> str:
    return "n/a" if n is None else f"{n:,}"


def judge(
    spec: TableSpec,
    files: List[SftpFile],
    reg: Dict[str, FileLoad],
    aud: Dict[str, FileLoad],
    reg_rows: List[LoadRow],
    prod_rows: Optional[int],
    read_error: Optional[str] = None,
) -> TableResult:
    """Compare one table's links. A table that is still loading or whose files are still arriving is NOT FINAL: it is
    not compared yet, so no mismatch is reported for it."""
    reasons: List[str] = []
    counted = [f for f in files if f.state == COUNTED]
    waiting = any(f.state in (WRITING, NEW) for f in files) or in_flight(reg_rows)
    errors = [f"{f.name} ({f.error})" if f.error else f.name for f in files if f.state == UNREADABLE]
    if errors:
        reasons.append(f"could not read {len(errors)} file(s): " + ", ".join(errors[:5]))
    if read_error:
        reasons.append(read_error)

    names = {f.name for f in files}
    for f in counted:
        if not f.header_ok:
            reasons.append(f"first line of {f.name} has no key columns")
        r = reg.get(f.name)
        if r is None:
            reasons.append(f"not loaded: {f.name} has no registry row")
            continue
        if r.status != SUCCESS:
            reasons.append(f"not loaded: {f.name} registry status {r.status}")
            continue
        if r.source_rows is None:
            reasons.append(f"no source count in registry for {f.name}")
            continue
        a = aud.get(f.name)
        if a is None or a.status != SUCCESS or a.source_rows is None:
            reasons.append(f"no successful audit row for {f.name}")
        if f.rows != r.source_rows or (a is not None and a.source_rows is not None and a.source_rows != f.rows):
            reasons.append(
                f"row count of {f.name}: sftp {_fmt(f.rows)}, registry {_fmt(r.source_rows)}, "
                f"audit {_fmt(a.source_rows if a else None)}"
            )
    for name, r in sorted(reg.items()):
        if name not in names and r.status == SUCCESS:
            reasons.append(f"not on SFTP: {name} (in registry, no copy in the folders or Old files)")

    reg_sum = sum(r.source_rows or 0 for r in reg.values() if r.status == SUCCESS)
    aud_sum = sum(a.source_rows or 0 for a in aud.values() if a.status == SUCCESS)
    if reg_sum != aud_sum:
        reasons.append(f"registry vs audit source total: registry {_fmt(reg_sum)}, audit {_fmt(aud_sum)}")

    final = last_final(reg_rows)
    if final is None:
        reasons.append("no successful load in the registry")
    elif prod_rows is None:
        reasons.append("PROD count could not be read")
    elif prod_rows != final:
        reasons.append(f"PROD vs registry last final: PROD {_fmt(prod_rows)}, registry {_fmt(final)}")

    if waiting:
        status = NOT_FINAL
        reasons = [f"still being written: {f.name}" for f in files if f.state == WRITING]
        reasons += [f"arrived recently, not in the registry yet: {f.name}" for f in files if f.state == NEW]
        if in_flight(reg_rows):
            reasons.append("a load is running or pending for this table")
    elif read_error or errors or prod_rows is None:
        status = ERROR
    elif reasons:
        status = MISMATCH
    else:
        status = OK
    return TableResult(
        token=spec.token,
        prod_table=spec.prod_table,
        status=status,
        reasons=tuple(reasons),
        sftp_files=len(counted),
        sftp_rows=sum(f.rows or 0 for f in counted),
        registry_source=reg_sum,
        audit_source=aud_sum,
        registry_final=final,
        prod_rows=prod_rows,
    )


# ---------------------------------------------------------------- settings, window and the mail text


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    enabled: bool
    sftp_root: str
    recipients: Tuple[str, ...]
    start: str
    stop: str
    retry_minutes: int
    grace_minutes: int
    writing_minutes: int


_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_ADDR = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PLACEHOLDER = "SET ON THE VM"


def parse_config(raw: object) -> Config:
    if not isinstance(raw, dict):
        raise ConfigError("row_counts.json must hold one JSON object")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ConfigError("enabled must be true or false")
    root = str(raw.get("sftp_root", ""))
    recipients = raw.get("recipients", [])
    if not isinstance(recipients, list) or not all(isinstance(a, str) and _ADDR.match(a) for a in recipients):
        raise ConfigError("recipients must be a list of e-mail addresses")
    if enabled and not recipients:
        raise ConfigError("recipients is empty")
    start = str(raw.get("start", "12:00"))
    stop = str(raw.get("stop", "23:00"))
    if not _HHMM.match(start) or not _HHMM.match(stop) or stop <= start:
        raise ConfigError("start and stop must be HH:MM, with stop after start, and before midnight")
    retry = int(raw.get("retry_minutes", 20))
    grace = int(raw.get("grace_minutes", 120))
    writing = int(raw.get("writing_minutes", 10))
    if not (5 <= retry <= 60 and 30 <= grace <= 480 and 1 <= writing <= 120):
        raise ConfigError("retry_minutes 5-60, grace_minutes 30-480, writing_minutes 1-120")
    if enabled and (not root or root.startswith(PLACEHOLDER)):
        raise ConfigError("sftp_root is not set on this machine")
    return Config(enabled, root, tuple(recipients), start, stop, retry, grace, writing)


def at_time(day: datetime, hhmm: str) -> datetime:
    h, m = hhmm.split(":")
    return day.replace(hour=int(h), minute=int(m), second=0, microsecond=0)


def history_row(run_day: str, r: TableResult) -> Dict[str, object]:
    """One line of the day-by-day history: counts and results only, no key values."""
    return {
        "day": run_day,
        "table": r.token,
        "result": r.status,
        "sftp_rows": r.sftp_rows,
        "registry_source": r.registry_source,
        "audit_source": r.audit_source,
        "registry_final": r.registry_final,
        "prod_rows": r.prod_rows,
        "key_source": r.key_source,
    }


def key_notes(results: Sequence[TableResult]) -> List[str]:
    """How the header test was set up for the tables in this run."""
    prod = sum(1 for r in results if r.key_source == "PROD primary key")
    recon = sum(1 for r in results if r.key_source == "recon key")
    none = len(results) - prod - recon
    return [
        f"Key columns for the header test: {prod} from the PROD primary key, {recon} from the recon list, "
        f"{none} with no key (header not tested for those)."
    ]


def weekly_notes(history: Sequence[Dict[str, object]], today: str, days: int = 7) -> List[str]:
    """Plain lines for the Friday mail: which days ran, which tables did not match on any day, and which were not final."""
    end = datetime.strptime(today, "%Y-%m-%d").date()
    start = end - timedelta(days=days - 1)
    latest: Dict[Tuple[str, str], Dict[str, object]] = {}
    for h in history:
        if isinstance(h.get("day"), str) and isinstance(h.get("table"), str) and start <= _day(str(h["day"])) <= end:
            latest[(str(h["day"]), str(h["table"]))] = h  # a day run twice: the later line wins
    week = list(latest.values())
    ran = sorted({str(h["day"]) for h in week})
    expected = [(start + timedelta(days=i)).isoformat() for i in range(days)]
    missing = [d for d in expected if d not in ran]
    line = f"Week to {today}: ran on {len(ran)} of {days} days"
    lines = [line + (f"; no run on {', '.join(missing)}" if missing else "") + "."]
    counts: Dict[str, int] = {}
    for h in week:
        if h.get("result") in (MISMATCH, ERROR):
            counts[str(h["table"])] = counts.get(str(h["table"]), 0) + 1
    if counts:
        worst = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        lines.append(
            "Did not match on at least one day this week: "
            + ", ".join(f"{t} ({n} day{'s' if n > 1 else ''})" for t, n in worst)
        )
    else:
        lines.append("No table failed to match on any day this week.")
    if ran:
        last = ran[-1]
        waiting = sorted(str(h["table"]) for h in week if h["day"] == last and h.get("result") == NOT_FINAL)
        if waiting:
            lines.append(f"Not final on {last}: " + ", ".join(waiting))
    return lines


def _day(text: str) -> date:
    return datetime.strptime(text, "%Y-%m-%d").date()


def render_mail(
    run_day: str, results: Sequence[TableResult], outside: Sequence[str] = (), notes: Sequence[str] = ()
) -> Tuple[str, str]:
    bad = [r for r in results if r.status in (MISMATCH, ERROR)]
    waiting = [r for r in results if r.status == NOT_FINAL]
    total = len(results)
    if not bad and not waiting:
        subject = f"[ERIC] Row counts {run_day}: all {total} tables match"
    else:
        subject = (
            f"[ERIC] ALERT Row counts {run_day}: {len(bad)} mismatch or error, "
            f"{len(waiting)} not final, of {total} tables"
        )
    lines = [
        f"ERIC row counts for {run_day}. Counts only. No key or patient value is read into this report. Nothing in the ETL is changed.",
        "",
        f"{'table':<22}{'result':<11}{'SFTP rows':>14}{'registry':>14}{'audit':>14}{'PROD':>14}{'final':>14}",
    ]
    for r in results:
        lines.append(
            f"{r.token:<22}{r.status:<11}{_fmt(r.sftp_rows):>14}{_fmt(r.registry_source):>14}"
            f"{_fmt(r.audit_source):>14}{_fmt(r.prod_rows):>14}{_fmt(r.registry_final):>14}"
        )
    if bad:
        lines += ["", "Mismatches and errors:"]
        for r in bad:
            lines.append(f"- {r.token}:")
            lines += [f"    {reason}" for reason in r.reasons[:12]]
            if len(r.reasons) > 12:
                lines.append(f"    ... and {len(r.reasons) - 12} more")
    if waiting:
        lines += [
            "",
            "Not final (a load was running or files were still arriving at the stop time; checked again tomorrow):",
        ]
        lines += [f"- {r.token}" + (f": {r.reasons[0]}" if r.reasons else "") for r in waiting]
    if notes:
        lines += [""] + list(notes)
    if outside:
        lines += [
            "",
            "Tables in the ETL registry that this check does not cover (not compared, listed for the table list): "
            + ", ".join(outside),
        ]
    return subject, "\n".join(lines) + "\n"
