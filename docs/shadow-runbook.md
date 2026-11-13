# Shadow runbook (P4 of the ADLC plan): Eric judges real mornings, scored against what really happened

Eric acts on nothing. Each day it reads a copy of the file audit's event log, gives its verdicts at fixed times, lets the Operator
propose (logged, never carried out) and lets the writers describe the result. A person records what really happened. The
scorecard compares the two. It needs no install on the VM and no new access: only a read-only copy of the audit's event log.

## What you do each day (about 2 minutes)
0. **On the VM, about 12:05**, copy the log and stamp the copy time (the stamp lets Eric judge 08:00 and 12:00 after the log goes quiet):
   ```
   $feed = '\\10.2.10.25\shares\MY DR NOW Analytics\Amaan\ERIC\audit_feed'
   Copy-Item 'C:\ETL_PROJECT\file_audit\events.jsonl' "$feed\events_latest.jsonl" -Force; (Get-Date -Format s) | Set-Content "$feed\events_latest.copied_at.txt"
   ```
1. **After 12:05 MST**, take a copy of the audit's event log and judge the day. By hand, from the project folder:
   ```
   python tools/refresh_audit_copy.py --source "<path to the event log copy>"
   python tools/shadow_day.py
   ```
   `refresh_audit_copy.py` saves `sandbox/audit_copy/events_YYYYMMDD_HHMMSS.jsonl`, never overwrites a copy, refuses a file with a line
   it does not recognise, and does not touch the source. `shadow_day.py` appends one record to `sandbox/shadow/days.jsonl`.
   Add `--writers template,deepseek` to include DeepSeek (key and endpoint settings as in `docs/reporter.md`).
2. **Record what really happened** (the part only a person knows):
   ```
   python tools/record_outcome.py --day 2026-11-12 --problem no --touches 0
   python tools/record_outcome.py --day 2026-11-13 --problem yes --first-notice 07:20 --first-load 08:03 --touches 2 --note "late files, loaded by hand"
   ```
   `--problem yes` means something really was wrong (late, empty, missing, failed). `--first-notice` is when a person or the audit first
   noticed. `--first-load` is when the real load started. Times are 24-hour MST. Entries are appended; a later entry for a day
   replaces the earlier one in the scorecard and the earlier stays in the file.
3. **See the scorecard** whenever you like:
   ```
   python tools/shadow_scorecard.py
   ```
   Writes `sandbox/shadow/scorecard.html`.

## Optional: run step 1 by itself at 12:10
Set where the copy comes from, then register the task (the same PowerShell cmdlet method as `docs/scheduling.md`):
```
[Environment]::SetEnvironmentVariable('ERIC_AUDIT_SOURCE', '<path to the event log copy>', 'User')
$a = New-ScheduledTaskAction -Execute '\\10.2.10.25\shares\MY DR NOW Analytics\Amaan\ERIC\etl-agent-demo\tools\run_shadow_day.bat'
$t = New-ScheduledTaskTrigger -Daily -At 12:10pm
Register-ScheduledTask -TaskName 'ERIC shadow day' -Action $a -Trigger $t -Settings (New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable)
```
Output goes to `sandbox/logs/shadow.log`. The laptop must be on at 12:10, or the task runs when it next starts (`-StartWhenAvailable`).

## Load list (optional): did the files load, not just arrive
The ETL log can hold SQL and values, so it is never copied. On the VM, `tools/extract_load_log.py` writes only time, table, file date and LOADED or FAILED to `audit_feed/loads_latest.jsonl` (plus a copy stamp). Run it on the VM after the audit copy:
```
python '\\10.2.10.25\shares\MY DR NOW Analytics\Amaan\ERIC\etl-agent-demo\tools\extract_load_log.py' --source C:\ETL_PROJECT\logs\etl_log.csv --out '\\10.2.10.25\shares\MY DR NOW Analytics\Amaan\ERIC\audit_feed\loads_latest.jsonl'
```
On the laptop, set `ERIC_LOADS_SOURCE` to that file (like `ERIC_AUDIT_SOURCE`); the daily task then copies it to `sandbox/load_copy/` and adds LOAD_FAILED (FAIL: failed and not loaded since) and LOADED_SO_FAR (INFO) to each verdict and the brief. Without it, loads are not judged and nothing else changes.

## Dead-man check (12:30)
`tools/deadman.py` checks that the daily chain ran: the audit copy and the load list reach 12:00, today's shadow record exists,
and today's 12:00 brief was written. It also lists any file from the last 3 days that failed to load and was never loaded after
(this catches failures after the 12:00 check, like `MDN_FULL__CLARITY_DEP_2` on 11/11). Result in `sandbox/deadman/status_<day>.txt`;
exit 1 means a PROBLEM. It sends nothing yet. Register it on the laptop (normal PowerShell):
```
$a = New-ScheduledTaskAction -Execute 'python' -Argument 'tools\deadman.py' -WorkingDirectory 'S:\MY DR NOW Analytics\Amaan\ERIC\etl-agent-demo'
Register-ScheduledTask -TaskName 'ERIC dead-man check' -Action $a -Trigger (New-ScheduledTaskTrigger -Daily -At 12:30pm)
```

## Morning brief
`tools/morning_brief.py --day D --at HH:MM` writes one plain message to `sandbox/brief/` (the daily task writes the 12:00 one): the verdict, files in, each problem, whether the same problem was seen on an earlier day and what was recorded then, what Eric would propose (never carried out) and what a person should do. It sends nothing. If the copy does not cover the time, it says "Not judged yet".

## How days are scored
- **Check times:** 07:00, 07:20, 08:00, 12:00 MST. A time the copy does not cover is not judged, and the day is marked incomplete and left
  out of the scores.
- **Alarm:** FAIL or ANOMALY at any check time. **Hit:** alarm and a real problem. **False alarm:** alarm and no real problem.
  **Miss:** no alarm and a real problem. **Quiet day:** neither.
- **Lead time:** minutes from Eric's first flag to the first notice by a person or the audit (positive = Eric earlier).
- **Avoidable wait:** minutes between Eric saying every usual file is in and the real first load.
- **Weekends:** same 08:00 cutoff as the morning gate (decision 2026-11-09), so a weekend morning with files after 08:00 counts as an alarm.
  The scorecard shows weekday false alarms separately.
- **Cost per day:** tokens times the price you pass with `--price-in` and `--price-out` (per million tokens). Nothing is hard-coded.

## What this proves, and what it does not
It shows how Eric's verdicts compare with real mornings: false alarms, misses, lead time and human touches. It does not run
anything against the pipeline. Anything beyond advice (act mode, the VM, the service account, cutover) needs its own approval, and
the production decision pack for Wed 11/25 is built from this scorecard.
