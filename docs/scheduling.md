# Scheduling Eric (demo laptop)

`tools\run_morning.bat` does three things in order: one Eric cycle, alert delivery (only if `ERIC_ALERT_SPOOL` is set to a
folder), then housekeeping (deletes run summaries and alerts older than 30 days, trims an oversized log). Output goes to
`sandbox\logs\scheduler.log`. The batch file exits with Eric's exit code, so the scheduler shows failures.

| Eric exit code | Meaning |
|---|---|
| 0 | Success, or no new files |
| 1 | A file failed or was refused: a person must look |
| 3 | The cycle crashed |
| 4 | Another Eric run is active (lock held); nothing was done |

To register it (a person runs this once; it is a change to the machine, so Eric and Claude do not do it). Use the full network path,
not the S: drive letter, and use these PowerShell commands (the classic `schtasks /Create` mangles the quotes in PowerShell): Task Scheduler does not see mapped drives, which gave error 0x80070002 (file not found) on 2026-11-09:

```
$a = New-ScheduledTaskAction -Execute '\\10.2.10.25\shares\MY DR NOW Analytics\Amaan\ERIC\etl-agent-demo\tools\run_morning.bat'
$t = New-ScheduledTaskTrigger -Daily -At 6:30am
Register-ScheduledTask -TaskName 'ERIC morning run' -Action $a -Trigger $t -Settings (New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries)
```

Remove it with `schtasks /Delete /TN "ERIC morning run" /F`. This is for the synthetic demo only. A production schedule needs its own
review, a service account, and the real alert sender (webhook or SMTP credential from Key Vault, never a file).

Alert delivery: `python tools\deliver_alerts.py --spool PATH` copies alerts to a folder as a local stand-in for email or Teams. The
real sender is a placeholder that refuses to run until a credential is wired in. Each alert is re-scanned before it is sent, a failed
send is retried next run, and delivered alerts are never sent twice.

Housekeeping by hand: `python tools\housekeeping.py` (dry run) or `--apply`.
