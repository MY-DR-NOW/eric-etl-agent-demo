# Eric: five working days to full Level 1 deployment (Fri 12/04 to Thu 12/10)

Amaan Kalemullah | MY DR NOW Analytics | written 2026-12-04

## Where Eric stands today (12/04)

| Area | State |
|---|---|
| Morning file watch (arrivals, empty, late, size) | Live in shadow since 11/05 on the laptop, and on the VM in dry-run (tasks ERIC VM 0810 / 1210) |
| Load list (did the files load, not just arrive) | Live (PR 46) |
| Dead-man check (Eric checks itself and the VM tasks) | Live, ALL OK on 12/03 |
| Morning brief, today page, short alert mail | Built; mail is in **file mode** (writes messages, sends nothing) |
| Scorecard after tuning (11/14 to 12/04) | 18 days: **10 hits, 2 false alarms (11/18, 11/30), 0 missed**, 5 quiet, 1 incomplete (11/25). Outcomes for 11/29 to 12/04 recorded 12/07 from the logs. Whole window since 11/05 (to 12/07): 28 days, 15 hits, 4 false alarms (incl. Sun 12/06), 0 missed |
| Tests | 424 automated tests, CI green (lint, types, tests on Python 3.8 and 3.12, secret scan) |
| Go-live criteria (approved 11/16) | 10 weekdays with 0 misses: met on recorded days. At most 1 false alarm a week: met. Privacy review: signed 11/19. VM dry-run week: running since 11/24. Dead-man daily: to confirm from history |

**The gap this plan closes:** Eric only judged the morning files, twice a day. It did not watch the rest of the ETL, so in the last
week a person found these problems by hand: a failed afternoon refresh (loads 102 and 103), a file audit that stopped writing for
hours (ETL-042), a downloader run that brought nothing new (ETL-045), and a load where every row was flagged bad (ETL-035).

## New: ETL Pulse (built 12/04, in this change)

Every 15 minutes, all day, Eric looks at every ETL process and mails a problem once, the first time it sees it.

| Process | What Pulse alerts on | Level |
|---|---|---|
| SFTP downloads | no downloader run by 07:00; failed files; nothing new by 09:30; a run that never finished | CRITICAL / WARN |
| File audit | audit not written for 30+ min after new downloads (ETL-042) | WARN |
| Morning gate | morning set not confirmed by 09:30 (WARN) / 12:00 (CRITICAL); weekend 11:00 / 14:00 | WARN / CRITICAL |
| Table loads | a table failed and was not reloaded; a run summary with failures; every row flagged bad (ETL-035); no ETL activity by 10:00 | CRITICAL / WARN |
| ETL lock | lock not refreshed for 20 min (the run died and blocks all other runs); a run holding the lock 5+ hours | CRITICAL / WARN |
| Schema check | STG or PROD schema check not SUCCESS | CRITICAL |
| Afternoon refresh | a refresh failed (new id in failed_loads); cutoff passed; poller silent 20+ min with no refresh running | CRITICAL / WARN |
| ETL log format | most of today's log lines are in a shape Eric cannot read (a new pipeline release): Eric says it is blind | CRITICAL |
| Eric's own sources | a source Eric cannot read is reported, never guessed | WARN |

It also writes a status board (`board.html`, refreshed every 5 minutes) showing every process as a green, amber or red card, today's
check marks, and the open items with what to do. The board is copied to the share so anyone on the team can open it.

Rules: `watch/pulse.py`. Thresholds: `watch/pulse_rules.json` (optional; tune without a code change). Collector: `tools/pulse_collect.py`
(times, counts, table names and fixed words only; never a log message, SQL text or field value). Runner and board: `tools/pulse.py`.
VM task: `ERIC VM Pulse`, every 15 minutes (`tools/run_eric_pulse.bat`), registered by `vm/install_eric_vm.ps1`. Tests:
`tests/test_pulse.py` (30 tests, replaying this week's real incidents).

## Status as of Fri 12/04 evening

| Item | Status |
|---|---|
| ETL Pulse code, rules, collector, runner, board | Done. 432 tests pass on CI (main); lint, types clean |
| Real-data check: downloader logs from the share, sample VM files | Done. All 8 processes OK, exit 0 |
| Alert path: a real problem is mailed once; a failed send is retried | Done (fake SMTP tests) |
| Installer: zip hash, manifest, tests, task definitions | Done in a scratch folder with tasks skipped. Tasks not registered (VM only) |
| VM package | Built: `eric_vm_20261204.zip` in `sandbox\package` |
| Runbook for the VM | Done: `docs/eric-pulse-runbook.md` |
| PR #65 merge | **Needs Amaan** (merges are human; CI rerun after the test fix) |
| Install on the VM | **Needs Amaan / VM admin** (cannot be done from the laptop) |
| Mail switch to send | **Needs Amaan** (decision, Tue 12/08 at the earliest) |
| Record missing outcomes (11/29, 11/30, 12/01, 12/03, 12/04) | **Needs Amaan** (values are his to record) |
| Mon to Thu checks, DEV pipeline log, demo | Later days; need the VM and the new pipeline's DEV log |

## The five days

| Day | Build / do | Owner | Done when |
|---|---|---|---|
| **Fri 12/04** | ETL Pulse built and tested (done). Review and merge the PR. Build the VM package (`python tools\make_vm_package.py`) and install on the VM in file mode. Add `"PULSE"` to `send_on` in `C:\ERIC_config\eric_mail.json` so Pulse writes its messages to the outbox. Record the missing outcomes (11/29, 11/30, 12/01, 12/03) with `tools\draft_outcome.py`. | Amaan (merge, install); Eric work done | `ERIC VM Pulse` shows in Task Scheduler and `C:\ERIC\sandbox\pulse\board.html` exists |
| **Mon 12/07** | First full weekday of Pulse in dry-run. Check the board at 07:30, 09:30, 12:30, 15:00 and read `C:\ERIC\sandbox\mail\`. Tune thresholds in `pulse_rules.json` (gate times, quiet minutes) against what really happened. Confirm VM task names and the request-limit wording (improvement plan items 3 and 6). Check the weekly success row. | Amaan | Every Pulse message that day was either a real problem or is tuned away |
| **Tue 12/08** | **Mail go-live decision (Level 1).** If Monday was clean: set `"mode": "send"`, recipients = the Eric list (Amaan only for now), run `tools\mail_selftest.py`, confirm the test mail arrives. Retire the laptop routine (VM is the judge). Plan the SMTP move to OAuth with the storage monitor (Microsoft ends basic auth at the end of December). | Amaan decides; Vaibhavi informed | Test mail received; first real Pulse or brief mail received |
| **Wed 12/09** | **New ETL pipeline readiness.** Point Pulse at the new pipeline's log in DEV (`ERIC_ETL_LOG=<DEV log>`, run `python tools\pulse.py`) and confirm the FORMAT check stays quiet. If the new code writes different lines, update `tools/pulse_collect.py` the same day (tests first). Add proposal text for the top incidents (stale lock, failed table, failed refresh): Eric proposes the exact fix, a person runs it. | Amaan; Eric work | Pulse reads the new pipeline's log with no FORMAT alert |
| **Thu 12/10** | **Management demo and sign-off.** Show the board, a real alert mail, the scorecard (`tools\pack_numbers.py`) and this plan. Ask Vaibhavi to sign Level 1 as live. Refresh `docs/decision-pack.md`. | Amaan, Vaibhavi | Level 1 signed live; four-week Level 1 review date set |

## What "fully deployed" means at the end of Thursday

* Eric runs only on the VM, as the service account, three tasks: 08:10 and 12:10 briefs, Pulse every 15 minutes.
* Eric mails the team list the first time it sees any ETL problem, at most once per problem; CRITICAL at any hour, WARN 06:00 to 20:00.
* The status board is on the share for anyone to open.
* Eric still changes nothing in the ETL. It tells, and proposes the fix in words.

## After the five days: from telling to fixing (Levels 2 to 4)

Approved policy (decision pack, 11/16): Eric may act only after **four weeks at Level 1 with no misses**, one action type at a time,
each with a rollback and a DEV rehearsal. In order of value from this month's incidents:

1. Level 2: re-run Eric's own copies and checks; open a tracker row in `ETL_ISSUE_LOG.xlsx` for each CRITICAL.
2. Level 3: clear a stale ETL lock after proving the holding process is gone; restart the file audit task when it stops writing.
3. Level 4: reload one failed table; rerun a failed afternoon refresh. Each needs Amaan's written approval per action type.

Earliest Level 2 request: **Thu 2027-01-07** (four weeks after 12/10).

## Risks

| Risk | Control |
|---|---|
| Too many mails in the first week | dry-run Monday before send; one mail per problem; thresholds in a file |
| New pipeline changes the log | FORMAT check alerts the same day; reader fix is a small change with tests |
| Eric's service account cannot read the downloader share | the source alert says so; same fix as the file audit's share sign-in |
| SMTP basic auth ends in December | move with the storage monitor; file mode keeps every message on disk meanwhile |
| One person knows Eric | runbook, this plan, tests; backup on-call Vaibhavi |
