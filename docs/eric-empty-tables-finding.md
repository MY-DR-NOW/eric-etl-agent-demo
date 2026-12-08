# Tables that arrive empty: 11/05 to 12/06 (replay, read-only)

Written 12/09 by the ERIC upgrade builder (P6). Source: `tools/replay_mornings.py` over the audit copy, 11/05 to 12/06, verdicts unchanged by the holiday calendar.

## Finding

About 30 tables arrive as empty files on most days, weekdays and weekends alike. At 12:00 the EMPTY_FILE finding lists 11 to 31 tables every day from 11/25 to 12/06. The same 30 tables appear on Sun 11/29 and Sun 12/06, and also on Mon 11/30, Thu 12/03 and Fri 12/04, where they gave a FAIL.

So the 12/06 Sunday false alarm is **not** a weekend-only pattern. A Sunday-only regime would be wrong and was **not** added.

| Day | Empty at 12:00 | Same as the 30 |
|---|---|---|
| 2026-11-25 | 24 | 24 |
| 2026-11-26 | 21 | 20 |
| 2026-11-27 | 29 | 28 |
| 2026-11-28 | 29 | 29 |
| 2026-11-29 | 31 | 30 |
| 2026-11-30 | 29 | 28 |
| 2026-12-01 | 11 | 11 |
| 2026-12-02 | 23 | 22 |
| 2026-12-03 | 25 | 24 |
| 2026-12-04 | 25 | 24 |
| 2026-12-05 | 23 | 23 |
| 2026-12-06 | 30 | 30 |

## What is needed before any change

1. Amaan and the feed owner decide what these tables are: legitimately empty most days (no data in the source), or a feed or load problem.
2. If they are legitimately empty, the right change is an explicit `small_ok` or `not_due` list in `watch/regimes.json`, agreed with the owner, with its scope and an end date. Eric should not quietly stop judging them.
3. Only then is the 12/06 replay expected to pass.

## The 30 tables (names only)

MDN__APPT_COMPLETE_STAT, MDN__ARPB_VISITS, MDN__BILL_AREA, MDN__CLARITY_CARRIER, MDN__CLARITY_COMPONENT, MDN__CLARITY_DEP, MDN__CLARITY_EAP, MDN__CLARITY_EAP_2, MDN__CLARITY_EDG, MDN__CLARITY_EPM, MDN__CLARITY_EPP, MDN__CLARITY_EPP_2, MDN__CLARITY_HM_TOPIC, MDN__CLARITY_LOB, MDN__CLARITY_MEDICATION, MDN__CLARITY_PRC, MDN__CLARITY_RMC, MDN__CLARITY_TDL_AGE, MDN__CL_UB_REV_CODE, MDN__DiagnosisDim, MDN__FIN_DIV, MDN__FIN_SUBDIV, MDN__IB_MESSAGE_REMARKS, MDN__IDENTITY_ID_TYPE, MDN__MedicationDim, MDN__PAT_INIT_CANC, MDN__PLAN_GRP_BEN_PLAN, MDN__PLAN_GRP_OT, MDN__PROV_INIT_CANC, MDN__ROSTER_PERIOD

## Decision (12/09): expected empty

Amaan confirmed the 30 tables are expected to arrive empty. Added as `empty_ok` in `watch/regimes.json` (from 11/25, every day, review by 2027-01-15). Empty files for these tables are reported as INFO (EXPECTED_EMPTY), not EMPTY_FILE FAIL.

Replay 11/05 to 12/06, before and after (`sandbox/replay_before.txt` vs `sandbox/replay_after2.txt`):

- Days scored as problems in the outcomes (11/25, 11/26, 11/27, 11/29, 12/01, 12/02, 12/03, 12/04): all still FAIL by 08:00. Earlier FAILs on 11/25 (07:20) and 11/27 (07:00) now come at 08:00, because the empty files no longer raise FAIL. Lead time on those days is an hour shorter at the first warning.
- 11/30 (no problem) still FAIL at 08:00: another empty table outside the 30 (MDN__DepartmentDim).
- 12/06 (no problem): FAIL becomes ANOMALY (SIZE_SHORT on six PRE_AR tables; not decided here).
- Saturdays 11/28 and 12/05: FAIL becomes PASS.

Still open: the six PRE_AR tables with short files on weekends (12/06), and the empty DepartmentDim on 11/30.
