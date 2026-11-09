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

ACTOR_CHECKER = "checker"
ACTION_NONE = "none"  # the Checker only observes; actions belong to the Operator (later phase, advise mode)


def open_log(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute(DDL)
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
