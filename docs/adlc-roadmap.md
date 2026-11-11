# Eric to the full ADLC: 20-day plan (Tue 2026-11-10 to Sun 2026-11-29)

Goal: Eric becomes the agentic layer around the EPIC ETL pipeline (watch, check, decide, report, with people approving), and later the
framework that runs it. This plan does the first part in 20 days and sets up the second. It never touches the real pipeline, real
patient data or production. Everything Eric reads in the 20 days is operational metadata (file names, sizes, times, counts, statuses).

## 1. Where Eric fits in the ADLC (stages S0 to S8 of docs ADLC_AGENTIC_ETL_DESIGN)

| Stage | Real ETL today (Vaibhavi's pipeline, our audit) | Eric today | Eric adds |
|---|---|---|---|
| S0 download, S2 discovery | downloader, file audit (live since 11/04) | file allow-list, approved fingerprints | reads the audit's event log (read-only copy) |
| S1 run lock | run lock (Fix 8) | run lock (etl/runlock.py) | lock state in the Checker |
| S3 file checks | v9 complete-file check (built, not installed) | synthetic gate, size and hash checks | same checks as Checker gates on metadata |
| S4 to S6 stage, merge, registry | v2 pipeline | same flow in SQLite and a tested SQL Server step | not replaced; Eric reads the results |
| S7 post-load | load watch, restore mail | run summary | Checker with history bands (same weekday, last 30 runs) |
| S8 alerting | mails | counts-only alerts, spool, delivery | one ranked daily message; VM mailbox sender |
| Agents | design and an offline proof of concept | Claude agent, strict command guard, grader | Operator (advise mode), Checker, decision log, model provider layer |

## 2. Architecture and rules that do not change
- **Deterministic first.** Gates and the Checker are plain code. A language model only writes text or picks one action from an allow-list
  after a gate failed. It is never in the loading path, the gate or the schedule, and every call has a timeout and a plain-text fallback.
- **Network stays out of the pipeline process.** Model calls run in a separate "reporter" process, like shadow_compare. The payload is
  checked against an allow-list of fields before anything is sent; a payload that fails the check is not sent.
- **Untrusted text is data.** File names, error text and alert text can carry instructions. They are passed as quoted data, the Operator
  can only return an action from the playbook, and a red-team set tries to make it do otherwise.
- **Provider-agnostic.** One small interface: Claude (as today, through Claude Code) or DeepSeek (OpenAI-style HTTP API using the
  standard library). Model name and endpoint are settings, not code. The key lives in an environment variable on the machine that runs it,
  never in the repo, a file or chat; a vault later.
- **People approve.** Advise mode only in the 20 days. No agent action against a real system.

## 3. Phases, demos and pass criteria

| Phase and dates | Build | Demo output | Passes when |
|---|---|---|---|
| P0 align, Nov 10 to 11 | status report out, decisions collected (section 5) | Eric demo to the team; one-page status | owners, reviewers and the model scope are named |
| P1 Eric reads real metadata, Nov 12 to 16 | event reader with a field allow-list; Checker (PASS, FAIL, ANOMALY); decision log; replay of 11/05 to 11/09 mornings | Demo 1 (Mon Nov 16): replay timeline page with Eric's verdict beside what really happened | 11/06 late morning flagged; 11/05 manual start flagged; zero false FAIL on the good days |
| P2 report writer, Nov 17 to 19 | reporter process, provider layer, payload check, grader extended | Demo 2 (Thu Nov 19): same scenarios written up by a template, Claude and DeepSeek with a scorecard, plus the payload log | every report passes the grader; payload log shows only allowed fields; fallback works with no key |
| P3 Operator in advise mode, Nov 20 to 24 | playbook as data; Operator proposes one action per failure; approval step; red-team set | Demo 3 (Tue Nov 24): late, empty, growing, wide and bad-header scenarios with proposals and approvals | 100% of proposals are in the playbook; every injection attempt is blocked; decisions logged |
| P4 shadow and proof, Nov 17 to 25 (runs beside P2 and P3) | daily shadow run on each real morning's metadata copy; scorecard | Final demo (Wed Nov 25): 7 real mornings, Eric against the audit and gate mails, plus the evidence pack and a production decision pack | scorecard published with false alarms, misses, lead time, human touches |
| Buffer, Nov 26 to 29 | Thanksgiving week, slip, review fixes | none | none |

### P1 detail
Eric gets a read-only copy of the audit's `events.jsonl` (the share already holds dated copies). A reader keeps only named fields and
refuses a line with anything that looks like a sign-in name, a server name or a patient value. The Checker applies the v9 gate rules
to those events and compares them with history. Decisions go to a local table shaped like the proposed `ETL_AGENT_DECISIONS`. The
existing proof of concept (`dev_pipeline/agentic`, 7 made-up scenarios) is ported in as the first tests, not rebuilt.

### P1 status (2026-11-09)
Built: event reader with field allow-list, Checker, decision log and replay tool. See `docs/watch-layer.md`. Replay of 11/05 to 11/09 runs;
11/06 is flagged at 07:20 and weekdays show no false FAIL. Weekends FAIL at the 08:00 cutoff (files land about 09:05), the same as the real gate's rule.

### P2 detail
Input is the Checker's JSON, never raw events. The reporter writes the plain-language message (what arrived, what is late, whether a
person must step in) and ranks items. Scorecard rows: model, grader pass rate, wrong or invented facts, length, cost per day.
DeepSeek and Claude are scored by the same deterministic grader; no model judges another.

### P2 status (2026-11-09)
Built offline: payload allow-list, writers (template, DeepSeek, Claude), grader, fallback, payload log, scorecard tool. See `docs/reporter.md`.
Live runs of DeepSeek and Claude wait for the keys and the DeepSeek model name.

### P3 detail
Playbook (from the design): wait and re-poll, defer, quarantine, retry with fewer workers, mark stale run, skip table, escalate.
Nothing else is accepted, and "Checker says PASS" is the only way a stage passes. Approval is a one-line reply that is logged.

### P3 status (2026-11-10)
Built: playbook as data, Operator in advise mode, optional model chooser with strict validation, approval step, decision and approval logs, red-team set (17 attempts, all blocked), Demo 3 tool. See `docs/operator.md`.
Not covered: wide and bad-header scenarios (the event log has no column counts).

### P4 detail
No install on the VM and no new access: Eric runs on the laptop against the share copy, each morning at a fixed time, and writes one
message. Their gate and audit mails are the reference. This produces the real-world evidence the production decision needs.

### P4 status (2026-11-10)
Built: dated audit-copy refresh, outcome recorder, daily shadow runner (Checker, Operator, writers), scorecard and evidence page. See `docs/shadow-runbook.md`.
Needs from you: a fresh read-only copy of the audit event log each day, and the real outcome of each morning.

## 4. What the 20 days do not deliver
- Eric running the real ETL, or acting on it. That is act mode and cutover, after the approvals below.
- Any model call on real row data. Not planned, not permitted.
- Their pipeline changes. Their audit, gate and night load keep running as they are.

## 5. Decisions needed

| Decision | Who | Needed by |
|---|---|---|
| Written scope of the DeepSeek approval | IT and Data team | DONE 2026-11-09: Amaan states DeepSeek is fully approved for any purpose (written confirmation not seen by Eric). Eric still sends metadata only; that is a design rule, not an approval question |
| Read-only copy of the audit event log for Eric, and confirmation it holds no sign-in or server names | Amaan, Vaibhavi | Nov 12 |
| Who reviews Eric for compliance | IT and Data team | Nov 16 |
| Model name and endpoint to use for DeepSeek | Amaan | Nov 16 |
| Production decision pack reviewed (shadow results, Operator in advise mode) | Vaibhavi, IT and Data | Nov 25 |

## 6. Scorecard (measured in P4)
False alarms per week, missed issues, minutes between the first sign of trouble and Eric's flag, human touches per week, cost per day,
and share of reports that pass the grader.

## 7. After day 20 (order, each needs its own approval)
1. Act mode for low-risk actions only (wait, re-poll, defer), with a kill switch.
2. Eric on the VM with a service account and the VM mailbox sender.
3. Orchestrator state machine for S0 to S8 that calls the existing pipeline entry points.
4. Cutover decision: Eric starts the ETL, with the current tasks as fallback.
Prerequisites already named in the design: Fixes 1, 3, 6, 8, 9 and 10 live in PROD, history tables for baselines, a read-only Checker
login, an approved model route, and Privacy and Security sign-off on what agents see.
