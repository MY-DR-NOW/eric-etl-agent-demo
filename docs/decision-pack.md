# Eric: production decision pack (draft, for Wed 2026-11-25)

Amaan Kalemullah | MY DR NOW Analytics | draft 2026-11-16, numbers to be refreshed on 11/25 with `python tools/pack_numbers.py`

## 1. The decision asked for
Approve **Level 1 (Inform)**: Eric runs on the VM under the service account and sends its own morning brief and alerts to the data
team, alongside the current gate and audit mails. Eric still acts on nothing. Everything above Level 1 needs its own decision later.

| Level | Eric can | Status |
|---|---|---|
| L0 Watch | read metadata, judge, write, propose | live in shadow since 11/05 |
| **L1 Inform** | send the brief and alerts itself; run unattended on the VM | **this decision** |
| L2 Low-risk act | wait, re-check, re-copy, open a ticket | later, after 4 weeks at L1 |
| L3 Run the day | start and stop the existing jobs (gate, night stop, put-back) | later, after DEV rehearsal and sign-off |
| L4 Fix and heal | playbook fixes (quarantine, retry, skip a table) | later, each with a rollback |

## 2. What Eric is and does today
Every morning Eric reads a copy of the file audit (names, sizes, times) and a safe load list (time, table, date, LOADED/FAILED). It
judges the morning at 07:00, 07:20, 08:00 and 12:00 against the recent past and recorded schedules, names earlier days with the same
problem, proposes an action from a fixed playbook (never carried out), writes one plain brief, and checks that its own daily steps ran.

## 3. Evidence: the shadow scorecard
A person records what really happened each morning; the scorecard compares Eric with that. The rules were tuned on 11/13 using the
days up to then, so the days after are reported separately as the honest test.

<!-- paste the output of: python tools/pack_numbers.py -->
| Window | Days | Hits | False alarms | Missed | Quiet | Not scored yet |
|---|---|---|---|---|---|---|
| tuned on (scored on the days the rules were tuned with), 2026-11-05 to 2026-11-13 | 9 | 4 | 1 | 0 | 4 | 0 |
| after tuning (the honest test), 2026-11-14 to 2026-11-16 | 3 | 0 | 0 | 0 | 2 | 1 |

What the hits were:
- 11/05 and 11/06: files slower than usual, flagged at 07:20.
- 11/09: 10 usual MDN files missing at 08:00 (they arrived about 18 hours late).
- 11/11: the same 10 files never arrived. Eric's memory showed the same pattern on 10/31 and 11/09.

Also found by Eric but outside the scored mornings: `MDN_FULL__CLARITY_DEP_2` failed to load on 11/11 at 16:06 and was never retried
(dead-man check).

## 4. Safety and privacy
| Claim | Proof |
|---|---|
| Eric never sees patient data | readers keep allow-listed fields only (`watch/events.py`, `watch/loads.py`); the ETL log's message text is dropped on the VM before anything is copied (`tools/extract_load_log.py`, test with a SQL line holding a name and a date) |
| Model calls carry metadata only | payload allow-list and payload log (`watch/report.py`, `sandbox/reports/payloads.jsonl`) |
| Eric cannot act | no execute function in `watch/`; proposals are logged as "waiting for a person" |
| Text inside files or logs cannot steer it | actions only from `watch/playbook.json`; 17 of 17 red-team attempts blocked |
| It is tested | 335 automated tests, 5 required CI checks (lint, types, tests on Python 3.8 and 3.12, secret scan) |
| It does not touch the pipeline | reads copies only; no database login; no change to the ETL, gate or night control |

## 5. What Level 1 needs (owners to confirm)
| Need | Why | Owner |
|---|---|---|
| Run the VM copy and Eric's tasks as `LIVN\svc-vbmtasks` | today the copies are by hand and the tasks need Amaan's laptop on | Vaibhavi |
| A folder for Eric on the VM | run beside the storage monitor, not on a laptop | Vaibhavi |
| Sender mailbox and recipients for the brief and alerts | reuse the storage monitor's mail setup | Vaibhavi, IT |
| A named reviewer for privacy and security | sign off the data flow in section 4 | IT and Data team |
| A business owner and an on-call person | who acts on a "Problem" brief | Data team lead |

## 6. Cost
- Model use: DeepSeek on metadata only, a few short prompts a day; cents per day. The template writer works with no model at all.
- Running: the existing VM; no new servers or licences.
- People: about 2 minutes a day to record what really happened, until Level 1 removes the hand copies.

## 7. Risks and controls
| Risk | Control |
|---|---|
| False alarms erode trust | CRITICAL-only mail by default; weekly review of every alert; recorded schedules (`watch/regimes.json`) for known changes |
| Eric's own chain stops | dead-man check; the current gate and audit mails keep working without Eric |
| Rules tuned to a few days | report the after-tuning window separately; review the scorecard weekly |
| Schedule changes not told to Eric | a schedule change is not done until the regime file is updated |
| Model provider outage | template writer fallback, no network needed |
| One person knows it | runbook, plain docs, tests; a second reviewer named in section 5 |

## 8. Recommendation
Approve Level 1 once the owners in section 5 are named, with a four-week review at L1 before any request for Level 2.
