# Eric on the VM (dry-run first)

Vaibhavi agreed (2026-11-16) that Eric may run on the VM as `LIVN\svc-vbmtasks` once it is fully verified. This is how, in two stages.
Nothing here touches `C:\ETL_PROJECT`, the ETL, the gate, the night control or a database. Eric reads the audit log and the ETL log in
place and writes only under its own folder (default `C:\ERIC`).

## Stage 1: dry-run week (mail mode "file")
1. On the laptop, from the project folder: `python tools\make_vm_package.py`. Note the zip path and the SHA-256 it prints.
2. Copy the zip to the VM (for example through the share).
3. On the VM, in Windows PowerShell:
   ```
   powershell -ExecutionPolicy Bypass -File <unzipped vm folder or share path>\install_eric_vm.ps1 -Zip <zip> -Sha256 <hash>
   ```
   The script checks the hash, unpacks to `C:\ERIC`, checks every file against `MANIFEST.sha256`, runs the full test suite and only
   then registers "ERIC VM 0810" and "ERIC VM 1210". Windows asks for the service account's password; the script does not keep it.
   If the service account's Python is not on its PATH, add `-Python <full path to python.exe>` and set `ERIC_PYTHON` in the task.
4. Each run writes `C:\ERIC\sandbox\logs\eric_vm.log`, the brief, the dead-man status, the Eric today page and, in file mode, any
   message it would have sent to `C:\ERIC\sandbox\mail\`. Compare with the laptop for a week.

The install also registers "ERIC VM Pulse" (`tools\run_eric_pulse.bat`, every 15 minutes): the ETL Pulse reads the ETL log, the
lock file, the afternoon poller, the morning gate state, the audit file and the downloader logs, writes
`C:\ERIC\sandbox\pulse\board.html` (copied to the share as `eric_board.html`) and, when `"PULSE"` is in `send_on`, a message for
each new problem. See docs/eric-5-day-plan.md.

What each run does (`tools\run_eric_vm.bat 08:00` or `12:00`): load list from the ETL log (safe fields only) -> audit copy read
straight from the live log (`--stamp-now`) -> load copy -> shadow day (today and yesterday) -> brief -> dead-man check -> Eric today
page -> mail (file mode: written, not sent).

## Stage 2: go live (after the criteria in docs/decision-pack.md)
1. Create the Eric e-mail list. Put its address in `C:\ERIC\watch\eric_mail.json`:
   `"mode": "send"`, `"recipients": ["<list address>"]`, `"smtp_config": "C:\\ETL_PROJECT\\config\\config.json"`.
   The SMTP settings are read from that file's `smtp` block at send time (the same block the storage monitor uses); Eric never copies,
   logs or prints the password.
2. A message goes out when the brief says Look or Problem, or the dead-man check finds a problem, at most once per check time.
3. Note: Microsoft turns off SMTP basic authentication at the end of December 2026; the storage monitor and Eric move to OAuth together.

## Rollback
`Unregister-ScheduledTask -TaskName 'ERIC VM 0810','ERIC VM 1210' -Confirm:$false`, then delete `C:\ERIC`. To stop mail only, set
`"mode": "file"`.

## Laptop routine while the VM is in dry-run
Keep the laptop routine (VM copies at 12:05, laptop tasks at 12:10 and 12:30) until the VM's results match for a week; then retire it.
