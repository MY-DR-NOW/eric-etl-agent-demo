"""Made-up verdicts (no real data) for demos and tests of the report writers. Table names are invented."""

from __future__ import annotations

from datetime import date, time
from typing import List, Optional

from watch.checker import ANOMALY, FAIL, PASS, WAIT, Finding, Verdict

DAY = date(2026, 11, 12)


def scenarios() -> List[Verdict]:
    def v(verdict: str, as_of: time, arrived: int, ready: Optional[time], found: List[Finding]) -> Verdict:
        return Verdict(DAY, as_of, verdict, 100, arrived, ready, 7, found)

    return [
        v(PASS, time(8, 0), 100, time(7, 31), []),
        v(WAIT, time(6, 40), 12, None, []),
        v(ANOMALY, time(7, 20), 10, None, [Finding("PACE_BEHIND", "WARN", "x")]),
        v(FAIL, time(8, 0), 100, time(7, 40), [Finding("EMPTY_FILE", "FAIL", "x", ("DEMO_ORDERS", "DEMO_VISITS"))]),
        v(FAIL, time(7, 45), 96, None, [Finding("UNFINISHED_DOWNLOAD", "FAIL", "x", ("DEMO_LABS",))]),
        v(
            FAIL,
            time(8, 0),
            93,
            None,
            [Finding("MISSING_AT_CUTOFF", "FAIL", "x", tuple("DEMO_T%02d" % i for i in range(7)))],
        ),
        v(
            ANOMALY,
            time(8, 0),
            100,
            time(7, 36),
            [
                Finding("SIZE_SHORT", "WARN", "x", ("DEMO_CLAIMS",)),
                Finding("SIZE_GROWTH", "WARN", "x", ("DEMO_NOTES",)),
            ],
        ),
    ]
