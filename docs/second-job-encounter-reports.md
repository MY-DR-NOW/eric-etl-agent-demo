# Second job: MDN Encounter Reports (looked at 11/24)

Read from the share, read-only. Nothing in that folder was changed. Counts and dates only; no encounter-level data was opened.

## What it is

The daily "MDN Encounter Load and Availability Summary": encounter counts by payer and date bucket (open, not yet coded, and new).
Aggregate numbers only, so it fits Eric's privacy rules.

- **Old path (email):** Power Automate saves the email, `watch_inbox.py` reads the tables, a SQLite file and `dashboard.html` follow.
- **New path (SQL):** Harul's load tables, then `watch_sql.py` (every 5 minutes) and `refresh_from_sql.py`, which write `data_sql\`,
  `pull_status.json` and `dashboard_sql.html`. `reconcile.py` compares the two paths.

## State on 11/24

- The email path is idle: 16 emails archived, all in October, inbox and review empty, no extraction after 10/27. SQL is the live path.
- SQL path: 68 reporting loads, latest 11/24, `pull_status.json` says no issues, not late.
- Last reconciliation was 10/27: zero differences except 10/15 (30 cells) and 10/21 (52), which the guide explains as payers added to SQL before the emails.

## What a monitor would have caught

| Finding | Evidence | Why it matters |
|---|---|---|
| The SQL watcher could not read its secrets file from 11/20 12:53 to 11/24 10:41, about 4 days | `sql_watcher_log.txt`: "secrets file ... is not valid JSON" every cycle | The dashboard went stale and nobody was told. This is the same gap as Eric's audit watcher |
| "LATE" flags on weekends | 11/1, 11/7, 11/8, 11/14, 11/15 | Weekend loads land about 23:45 UTC (16:45 MST), weekday loads about 17:00 UTC; the one expected-load hour (13) does not fit both. Likely false alarms |
| Two loads on one day, one with no new total | 11/17 and 11/24 (loads 83, 91) | Reruns are normal; a monitor must not treat them as failures |
| Duplicate watcher starts | "already running; this copy is exiting" on 10/31, 11/2, 11/12, 11/16, 11/19, 11/21 | Harmless, but shows the task restarts daily |

Load times in the SQL tables look like UTC (a 19:33 load on 11/24 is 12:33 MST). To confirm with Harul.

## Why it is a good second job

It has Eric's shape: a feed lands daily, a person checks it, and a status file already exists (`pull_status.json` has `late`, `issues`, `last_error`, `last_pull_ok`). Eric only needs to read that file and the watcher log.

## Proposed steps

1. **Shadow reader (no change to their scripts).** A read-only check on the laptop that reads `pull_status.json`, the watcher log tail and the secrets file's validity (parse only, never print it). It judges: last good pull age, latest load date against today, any `last_error`, repeated "Cannot read" lines, and a load total far outside the last 14 days. Output: a daily brief in file mode, no mail.
2. **Same acceptance as Eric:** 10 weekday shadow days, 0 missed problems, at most 1 false alarm a week. The 11/20 to 11/24 outage is the first test case it must flag.
3. **Settle the rules with the owners:** the expected load time for weekdays and weekends, and what a rerun looks like.
4. **After Eric reaches Level 1:** pull the shared parts (mailer, outcomes, dead-man, alert levels) into one core, and put mail on for this job with the same list.

## Answers and decisions (11/24)

- **Owners:** Amaan owns the dashboard. Harul loads the data into SQL each day. A late or missing load is Harul's to fix; a stale or broken dashboard is Amaan's.
- **The email path:** it was the first version. Power Automate saved each daily report email to `inbox\`, `watch_inbox.py` read the two tables out of it, checked them against their own totals and stored them in SQLite for `dashboard.html`. SQL replaced it, so it is idle (last email 10/27).
  **Decision: retire it from monitoring.** Nothing watches `inbox\`, `archive\` or `dashboard.html`. The files stay as history and as the fallback if SQL ever has to be rebuilt from emails (`process_report.py --rebuild`). The watcher task can be switched off whenever Amaan chooses; nothing depends on it.
- **The secrets file:** the person who fixed it at 10:38 on 11/24 is unknown, and so is the cause. The shadow reader will check that the file parses (it never prints it), so a repeat is flagged the same morning.
- **Still open:** what decision someone makes from the dashboard, and by what time. Until that is known, the check uses "latest load date is today by mid-afternoon MST", with weekends judged separately.
