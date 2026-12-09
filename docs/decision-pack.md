# Eric: production decision pack (for the Thu 2026-12-10 sign-off)

Amaan Kalemullah | MY DR NOW Analytics | refreshed 2026-12-09. Numbers are from the scorecard run of 12/07; rerun `python tools/pack_numbers.py` on the machine that holds `sandbox/shadow` before the meeting.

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
| after tuning (the honest test), 2026-11-14 to 2026-12-04 | 18 | 10 | 2 | 0 | — | — |
| all days, 2026-11-05 to 2026-12-07 | 28 | 15 | 4 | 0 | — | — |

The all-days row includes the after-tuning days and 12/05 to 12/07. Its false alarms are 11/18, 11/30 and Sunday 12/06, plus one in the tuned window. Its one hit after 12/04 is Monday 12/07, a real problem that Eric flagged.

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
| It is tested | 517 automated tests (12/09), 5 required CI checks (lint, types, tests on Python 3.8 and 3.12, secret scan) |
| It does not touch the pipeline | reads copies only; no database login; no change to the ETL, gate or night control |

## 5. What Level 1 needs (answered by Vaibhavi, 2026-11-16)
| Need | Answer | Still to do |
|---|---|---|
| Run Eric on the VM as `LIVN\svc-vbmtasks`, with its own folder | Yes, once Eric is fully verified and confirmed working well | meet the go-live criteria below, then install |
| Sender and recipients for the brief and alerts | A separate email list for Eric | Amaan, 12/09: Vaibhavi and Amaan are always on the list. Set on the VM only (not in the repo), once the sign-off is done |
| Privacy and security review | Amaan | Signed off by Amaan 11/19 (draft in docs/privacy-security-review-draft.md). A second reader was not used, by Amaan's decision |
| Owner and on-call for a "Problem" brief | Amaan | Backup confirmed 11/19: Vaibhavi |

### Go-live criteria for the VM move ("fully verified")
Approved by Vaibhavi 2026-11-16. The VM dry-run (item 4) may start this week, in parallel with the weekday count.
The Eric e-mail list is Vaibhavi and Amaan (set on the VM only, not in the repo; decided 12/09).
1. At least 10 weekday shadow days after tuning (from 11/14) with 0 missed problems.
2. At most 1 false alarm a week over those days.
3. The dead-man check all OK on every one of those days (no missed copy, run or brief).
4. One week on the VM in dry-run (Eric runs as the service account and writes its brief to a file, sends nothing), matching the laptop.
5. Amaan's written privacy and security review done.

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
