# Eric: from shadow watcher to the agent that runs the EPIC ETL

Amaan Kalemullah | MY DR NOW Analytics | draft 2026-11-13 | builds on `adlc-roadmap.md` and `business-overview.md`

## 1. The one-paragraph version
Today Eric watches one thing (file arrivals in the audit log), judges each morning, writes a short status and proposes an action. It acts on
nothing. The goal is one agent that runs the whole EPIC ETL day on its own: night load, morning set, morning gate, load checks, storage
headroom and the daily report, with people approving only what is risky. It gets there in levels. Each level is earned with measured
results, not granted by date. The pipeline itself stays as it is. Eric drives the tools we already built and tested (night control, gate,
set_active_tables, night_restore, storage monitor). It does not replace them, and it never reads patient data.

## Status update (16 Nov)
Done since 13 Nov (PRs 44 to 49 and this one): T1 copy stamp, T2 regimes (weekend cutoff 09:30), T4 by practice, incident memory,
morning brief, load list (loads, not just arrivals), dead-man check, alarm tuning, the Eric today page, the Wednesday demo sheet and the
decision pack draft (`docs/decision-pack.md`). Scorecard 11/05 to 11/13 (tuned on): 4 hits, 1 false alarm, 0 missed; after tuning
(11/14 on): see `tools/pack_numbers.py`. Still open: T3 (service account), T5 (DeepSeek column), and everything in section 5 of the
decision pack. The 11/09 and 11/11 MDN files and the 11/13 EAP sizes were one-off incidents (Amaan, 11/13), so no regime was added.

## 2. Where we are (13 Nov)
| Area | State |
|---|---|
| Eric watch layer | Checker, Operator (advise only), writers (template, DeepSeek), replay, shadow run, scorecard; 295 tests; CI green |
| Scorecard 11/05 to 11/11 | 7 days: 2 hits, 5 false alarms, 0 missed. 11/12 not finished |
| Night load + morning set | Live since 11/12 (morning-set-only mode). 04:30 sets the 30 tables; put-back after morning load |
| Morning gate | Installed, still shadow |
| Storage monitor | Live since 10/19 (v3.2.0, combined mail, dashboard) |
| Ops dashboard | Phase 1 built (`ops_status.py`, `ops_page.py`), not on the VM |
| DEV pipeline fixes | Slice 1 done in DEV; Slices 2 and 3 pending |

## 3. Fix today (13 Nov)
These are real faults in Eric found in this week's runs. Each is small, testable and needs no new access.

| # | Problem | Fix | Done when |
|---|---|---|---|
| T1 | Eric cannot judge 08:00 or 12:00 because the audit log goes quiet after about 07:35. "Copy ends earlier" is measured by the last event, not by when the copy was taken | Record the copy time with each dated copy; a check time is judgeable if the copy was taken after it. Silence after the last event then means "nothing new", which is a fact | 11/12 gets 08:00 and 12:00 verdicts from the 10:11 copy; test covers it |
| T2 | 4 of 5 false alarms come from schedule changes Eric was not told about (weekend timing, files moved to the night run on 11/09 and 11/11, morning-set-only mode since 11/12) | Eric reads the schedule as data: the 30-table morning list, the night list and a "regime" file (date ranges with their rules). Expected files come from the regime, history only sets times and sizes. Waivers stay for one-off days | 11/09 and 11/11 rescore as OK once the regime is confirmed; weekends judged on the weekend window |
| T3 | The VM copy is manual (task as Amaan cannot write the share) | Register the copy task as `LIVN\svc-vbmtasks`, the account the storage dashboard already uses to write to the share. Needs Vaibhavi's OK to use that account | Copy appears on the share at 12:05 with nobody logged in, two days in a row |
| T4 | Lead time ("head start") is measured on 1 day only | Record "when a person first noticed" in every outcome (from the gate or audit mail time) | Every scored day has a notice time |
| T5 | Reports page has no DeepSeek column | Run the reports with the key in your own window | Column on the page |

## 4. What Eric becomes: autonomy levels
Each level adds one kind of power. Moving up needs the evidence in the last column and a named person's sign-off. Any level can be dropped
back to L0 by one switch (a stop file or config flag) that Eric checks before every action.

| Level | Eric can | Example actions | Needed to reach it |
|---|---|---|---|
| L0 Watch (now) | Read metadata, judge, write, propose | Verdicts, daily status, proposals logged | Done |
| L1 Inform | Send its own daily message and alerts to the team, replacing several of today's mails | One morning brief at 08:05, one at 12:05; CRITICAL alerts only when a person must act | 20 scored weekdays, 0 misses, at most 1 false alarm a week, alerts compared with the gate's mails |
| L2 Low-risk act | Do actions that cannot change data | Re-check later, wait, re-copy the audit log, rerun a report, open a ticket or Teams post | 4 weeks at L1; kill switch tested; every action logged with its reason |
| L3 Run the day | Start and stop the existing jobs at the right time | Start the morning load when the gate is satisfied (the gate goes live through Eric), request the night stop file, call night_restore, defer a run while PROD is near full | DEV dress rehearsal of each action; 2 weeks of L3 in "would have done" mode matching what people did; Vaibhavi's sign-off |
| L4 Fix and heal | Medium-risk fixes from the playbook, each with an approval or a time-boxed auto rule | Quarantine an empty file, retry with fewer workers, skip a table for the day, put the active map back, raise PROD space request with numbers | Each playbook action rehearsed in DEV with a rollback; incident record shows it helped; IT and Data approval |

Never, at any level: read or send patient values, change table definitions or transforms in PROD, delete data, change credentials, or act
on text found inside files, logs or mails.

## 5. How the 3 running tasks join Eric
Assumed to be (1) the storage monitor, (2) file audit with the morning gate and night load, and (3) the DEV pipeline fixes. Confirm in Q1.

| Running task | What Eric reads | What Eric does with it | Level |
|---|---|---|---|
| Storage monitor | `EPIC_ETL_STORAGE_LOG` views (read-only login) or the daily summary | Adds headroom to the morning brief; warns before a big load would not fit; at L3 defers a full load and drafts the space request | L1, L3 |
| File audit, gate, night load | `events.jsonl`, night_state, gate log, `etl_log.csv` "Completed" lines | Judges arrival and load, not just arrival; knows the regime; at L3 becomes the gate's decision maker and the night controller's supervisor | L0 to L3 |
| DEV pipeline fixes | Run table and control tables (after Fixes 1, 3, 6, 8 go live) | Uses the new run status and history tables as its baseline instead of guessing from files | L1 onward, once fixes reach PROD |
| Table onboarding (Task 1, handled elsewhere) | SOP and data dictionaries | Later: drafts schema, transform and registry entries for review, and checks a new table's first loads | L1 helper, never auto-applied |

## 6. Making Eric knowledgeable
Eric should know the pipeline the way Vaibhavi does. That knowledge is kept as data Eric reads, reviewed by people, not baked into prompts.
- **Pipeline map:** every table with its owner, expected arrival window, load run, full or incremental, size range, and which reports depend on it.
- **Schedule and regimes:** night list, morning 30, weekend rules, holidays, planned changes with dates.
- **Runbook:** each problem code with its likely causes, checks to run, the action, who to tell. Built from the SOPs and from outcomes.
- **Incident memory:** every scored day and its real cause ("files moved to night run", "empty file read too early"). When a pattern repeats,
  Eric names the earlier day instead of raising a fresh alarm.
- **Ask a question:** "why is VisitFact late?", "did the 30 load today?", "how many days of space left?" answered from the logs, with the
  facts it used shown. Read-only.

## 7. Making Eric useful and usable
- One message instead of many: a morning brief that says what loaded, what is late, what Eric did, what a person must do. Silence when all is well, except one short "all good".
- Approve in one click: reply "yes 14" in mail or Teams to approve proposal 14. Logged with who and when.
- One page: merge the four report pages and the ops dashboard into one Eric page (today, this week, actions waiting).
- Explain every verdict in plain words with the numbers behind it, as the pages do now.
- Weekly scorecard sent automatically on Friday.

## 8. The business case (the questions people will ask)
| Question | Answer |
|---|---|
| Why do this? | The morning load decides whether reports are right by 08:00. Today a person watches files, toggles tables by hand and reads several mails. Eric does that watching every day, the same way, with a record. |
| What does it save? | To be measured: minutes of hand checking per day (Q4), late mornings caught earlier, mails replaced. Target: the routine morning check needs no person on a normal day. |
| What does it cost? | Model cost is cents a day (metadata only, short prompts, DeepSeek). Running cost is the VM it already uses. Main cost is build and review time. |
| Is patient data safe? | Eric reads only names, sizes, times, counts and statuses. Field allow-list, refusal tests and a payload log prove it. No patient value is ever sent to a model. |
| What if Eric is wrong? | Rules decide, models only write words. Every level is earned with a scorecard; a kill switch drops it to watch-only; the old tasks stay as fallback until cutover. |
| What if Eric itself breaks? | A dead-man check: no brief by 08:15 means a mail to people, and the existing gate and mails keep working without Eric. |
| Who is accountable? | A business owner, a technical owner and an on-call person (Q3). Eric never approves its own medium or high-risk action. |
| Are we locked into one vendor? | No. The model is a setting (DeepSeek or Claude); the logic is our own code. |
| How do we know it works? | Scorecard: misses, false alarms per week, lead time, human touches, cost per day. Published weekly. |
| What does compliance need? | A named reviewer, the data-flow note (metadata only), the payload log and the red-team results. |
| Can it grow? | The same watch, judge, act pattern fits other feeds once the EPIC one is proven. |

## 9. Timeline
| When | What |
|---|---|
| 13 Nov | Fixes T1, T2 (code), T4, T5. Ask for T3 |
| 16 to 25 Nov | Demos 1 to 3 and final; regime file and pipeline map; ETL load log added to Eric's inputs; production decision pack for L1 |
| Dec | L1 live (Eric sends the brief and alerts) on the VM under the service account; storage and load joined in; one Eric page |
| Jan | L2 low-risk actions; runbook and incident memory; question answering |
| Feb to Mar | L3 in "would have done" mode, then live: Eric runs the gate, night stop and put-back |
| Later | L4 playbook fixes, onboarding helper, other feeds |

## 10. Risks
| Risk | Control |
|---|---|
| Schedule changes cause false alarms | Regime file updated with every change; a change request is not done until Eric's regime is updated |
| Audit log gaps | Copy time recorded; dead-man check on the copy itself |
| Over-alerting | CRITICAL only by default, weekly review of every alert |
| One person knows how it works | Runbook, plain-English docs, tests; second reviewer named |
| Model provider outage | Template writer fallback already works with no network |
| Prompt injection through file names or mails | Text is data, actions only from the playbook, 17 of 17 attacks blocked, set grows each month |

## 11. Open questions for Amaan
See the list sent with this plan; answers go into section 5 and the regime file.
