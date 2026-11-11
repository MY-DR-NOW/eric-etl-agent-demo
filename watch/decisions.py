"""Decision log: every verdict Eric gives is written to one append-only table, so each decision can be audited later.

The table is shaped like the proposed ETL_AGENT_DECISIONS in the ADLC design, kept in SQLite for now. It holds counts,
codes and table names only. There is no update or delete function on purpose.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any, Dict, List

from watch.checker import Finding, Verdict

DDL = """
CREATE TABLE IF NOT EXISTS agent_decisions (
    decision_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    decided_utc    TEXT NOT NULL,
    actor          TEXT NOT NULL,
    run_day        TEXT NOT NULL,
    as_of          TEXT NOT NULL,
    stage          TEXT NOT NULL,
    verdict        TEXT NOT NULL,
    action         TEXT NOT NULL,
    expected_count INTEGER NOT NULL,
    arrived_count  INTEGER NOT NULL,
    finding_codes  TEXT NOT NULL,
    detail_json    TEXT NOT NULL
)
"""

APPROVALS_DDL = """
CREATE TABLE IF NOT EXISTS agent_approvals (
    approval_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id  INTEGER NOT NULL,
    decided_utc  TEXT NOT NULL,
    approver     TEXT NOT NULL,
    outcome      TEXT NOT NULL,
    note         TEXT NOT NULL
)
"""

ACTOR_CHECKER = "checker"
ACTOR_OPERATOR = "operator"
ACTION_NONE = "none"  # the Checker only observes; actions belong to the Operator (later phase, advise mode)


def open_log(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute(DDL)
    conn.execute(APPROVALS_DDL)
    conn.commit()
    return conn


def _finding_dict(f: Finding) -> Dict[str, Any]:
    return {"code": f.code, "level": f.level, "text": f.text, "tables": list(f.tables)}


def record(conn: sqlite3.Connection, v: Verdict, decided_utc: datetime, stage: str = "S2-S3") -> int:
    cur = conn.execute(
        "INSERT INTO agent_decisions (decided_utc, actor, run_day, as_of, stage, verdict, action, expected_count,"
        " arrived_count, finding_codes, detail_json) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            decided_utc.strftime("%Y-%m-%d %H:%M:%S"),
            ACTOR_CHECKER,
            v.day.isoformat(),
            v.as_of.strftime("%H:%M"),
            stage,
            v.verdict,
            ACTION_NONE,
            v.expected,
            v.arrived,
            ",".join(v.codes()),
            json.dumps({"history_days": v.history_days, "findings": [_finding_dict(f) for f in v.findings]}),
        ),
    )
    conn.commit()
    return int(cur.lastrowid or 0)


def read_all(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    cur = conn.execute("SELECT * FROM agent_decisions ORDER BY decision_id")
    names = [c[0] for c in cur.description]
    return [dict(zip(names, row)) for row in cur.fetchall()]


def record_proposal(conn: sqlite3.Connection, p: Any, decided_utc: datetime, stage: str = "S2-S3") -> int:
    """Log an Operator proposal. `p` is a watch.operator.Proposal. The row's action is the proposed action id; nothing is run."""
    cur = conn.execute(
        "INSERT INTO agent_decisions (decided_utc, actor, run_day, as_of, stage, verdict, action, expected_count,"
        " arrived_count, finding_codes, detail_json) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            decided_utc.strftime("%Y-%m-%d %H:%M:%S"),
            ACTOR_OPERATOR,
            p.day,
            p.as_of,
            stage,
            p.verdict,
            p.action,
            0,
            0,
            p.code,
            json.dumps(
                {
                    "proposal_no": p.no,
                    "tables": list(p.tables),
                    "params": p.params,
                    "reason": p.reason,
                    "source": p.source,
                    "risk": p.risk,
                    "notes": p.notes,
                    "status": "proposed",
                }
            ),
        ),
    )
    conn.commit()
    return int(cur.lastrowid or 0)


def record_approval(
    conn: sqlite3.Connection, decision_id: int, decided_utc: datetime, approver: str, outcome: str, note: str
) -> int:
    cur = conn.execute(
        "INSERT INTO agent_approvals (decision_id, decided_utc, approver, outcome, note) VALUES (?,?,?,?,?)",
        (decision_id, decided_utc.strftime("%Y-%m-%d %H:%M:%S"), approver, outcome, note),
    )
    conn.commit()
    return int(cur.lastrowid or 0)


def read_approvals(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    cur = conn.execute("SELECT * FROM agent_approvals ORDER BY approval_id")
    names = [c[0] for c in cur.description]
    return [dict(zip(names, row)) for row in cur.fetchall()]
