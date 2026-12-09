# ETL Pulse: runbook (VM and laptop)

Short guide for the people who run it. Nothing here changes the ETL. Mail is live to Amaan only (since Mon 12/07). Team recipients are added after the Thu 12/10 sign-off.

## 1. Merge and package (laptop, Amaan)
1. Merge PR #65 on GitHub after CI is green (Amaan merges; CLAUDE.md says merges are human).
2. From the Eric repo folder: `python tools\make_vm_package.py`. Note the zip path and the SHA-256 it prints.
3. Copy the zip to the VM (through the share).

## 2. Install on the VM (Windows PowerShell, admin not needed)
```
powershell -ExecutionPolicy Bypass -File <vm folder>\install_eric_vm.ps1 -Zip <zip> -Sha256 <hash>
```
- The script checks the hash, unpacks to `C:\ERIC`, checks every file, runs the test suite, then registers three tasks:
  `ERIC VM 0810`, `ERIC VM 1210` (briefs) and `ERIC VM Pulse` (every 15 minutes).
- It asks for the service account password (`LIVN\svc-vbmtasks`). It never stores it.
- Rollback: `Unregister-ScheduledTask -TaskName 'ERIC VM 0810','ERIC VM 1210','ERIC VM Pulse' -Confirm:$false`, then delete `C:\ERIC`.

## 3. First checks on the VM (after the first 15-minute tick)
```
Get-ScheduledTask -TaskName 'ERIC VM Pulse' | Select-Object State
Get-ScheduledTaskInfo -TaskName 'ERIC VM Pulse' | Select-Object LastRunTime,LastTaskResult,NextRunTime
Get-Content C:\ERIC\sandbox\logs\eric_pulse.log -Tail 12
```
- `LastTaskResult` 0 means the batch ran. The log should show one line `pulse HH:MM: OK|WARN|CRITICAL; ...`.
- Open `C:\ERIC\sandbox\pulse\board.html` in a browser. Every card should show a real value, not "Eric cannot read this source".
- A CRITICAL or WARN with "cannot read" means a path is wrong. Fix the path (see section 5) and rerun.

## 4. Mail: when to switch (Amaan decides, not before the Monday dry-run)
- In `C:\ERIC_config\eric_mail.json` add `"PULSE"` to `send_on` (already in the shipped file), then wait.
- File mode writes every message to `C:\ERIC\sandbox\mail\`. Read those for a week.
- To go live (Tue 12/08 at the earliest): set `"mode": "send"`, `"recipients": ["<Eric list>"]`, `"smtp_config": "C:\\ETL_PROJECT\\config\\config.json"`, then run `python tools\mail_selftest.py` on the VM and confirm the test mail arrives.
- To stop mail at any time: set `"mode": "file"`.

## 5. Paths (only change if a check says "cannot read")
| What | Default |
|---|---|
| ETL log | `C:\ETL_PROJECT\logs\etl_log.csv` |
| ETL lock | `C:\ETL_PROJECT\etl_pipeline.lock` |
| Afternoon poller | `C:\ETL_PROJECT\afternoon\` |
| Morning gate state | `C:\ETL_PROJECT\file_audit\etl_load_state.json` |
| File audit | `C:\ETL_PROJECT\file_audit\events.jsonl` |
| Downloader logs | `\\zz010pswf000.livn.local\Shares\MY DR NOW Analytics\Epic\SFTP_Downloads\logs` |

Override with environment variables on the task (`ERIC_ETL_LOG`, `ERIC_ETL_LOCK`, `ERIC_POLLER_DIR`, `ERIC_GATE_STATE`, `ERIC_AUDIT_LOG`, `ERIC_SFTP_LOGS`).

## 6. Tuning (no code change)
Create `C:\ERIC\watch\pulse_rules.json` (or the repo's `watch\pulse_rules.json`) with only the values to change, for example:
```
{"gate_warn_weekday": "10:00", "etl_quiet_minutes": 90}
```
The defaults and their meanings are in `watch/pulse.py` (`DEFAULTS`).

## 7. What Pulse can and cannot see
- It reads only times, counts, table names and fixed status words. It never copies message text or SQL.
- If a new pipeline release writes lines it can't read, it raises a CRITICAL "ETL log format changed" alert the same day. The fix is a small change to `tools/pulse_collect.py`, with tests.
- It reads the ETL's files only. It does not start, stop or change any job.

## 8. Daily glance (2 minutes)
1. Open `board.html`. All green or amber with a known cause means fine.
2. Any red: read the "What to do" line. Act on it, or tell Eric's owner.
3. Once a week: look at `C:\ERIC\sandbox\pulse\history.jsonl` for repeats.

## Phone push (off until Amaan switches it on)

ERIC can send each new CRITICAL alert to a phone (ntfy). It is off in the repo and on the VM until these steps are done by Amaan.
The topic is a secret: never paste it into chat, a file, a ticket or a commit.

1. Create a topic name of 20 to 64 letters, digits, - or _ (for example from a password generator). Save it as one line in a file
   under `C:\ERIC_config\`, such as `C:\ERIC_config\eric_push_topic.txt`. Only that folder should be readable by the service account.
2. Subscribe the phone to that topic in the ntfy app.
3. In `C:\ERIC_config\eric_mail.json`, set `"push": {"enabled": true, "topic_file": "C:\ERIC_config\eric_push_topic.txt", "server": "https://ntfy.sh", "levels": ["CRITICAL"]}`.
   Keep the other keys as they are (mode, recipients, send_on, smtp_config).
4. Test with a drill, from the VM (C:\ERIC is the install folder): `python tools\drill.py --scenario request_limit --push`.
   The phone shows "[DRILL] ERIC CRITICAL: ..." within a minute. Nothing real is touched.
5. To turn it off: set `"enabled": false`. Nothing else changes.

## Column check (off until Amaan sets two VM settings)

ERIC can read only the first line (the column names) of each file that arrives today, and warn when the names change from the
last normal day. Approved by Amaan 12/08. It is off until both settings are set on the VM:

1. Set `ERIC_INBOX_DIR` (system environment variable) to the downloader's root folder, the `SFTP_Downloads` folder on the share.
   ERIC reads each table folder under it (and the `Caboodle` table folders), so the root is the value, not one table's folder.
   Use the network path (the `\\` form), since the VM's session does not map the drive. Do not paste the path into chat or a
   file if it contains a server name.
2. Set `ERIC_READ_HEADERS` to `1`.
3. Restart the ERIC VM Pulse task, or wait for its next 15-minute run.
4. Check: `C:\ERIC\sandbox\pulse\state.json` gains a `header_latest` entry after the next normal morning.
5. To turn it off, set `ERIC_READ_HEADERS` to `0` (or remove it). Nothing else changes.
