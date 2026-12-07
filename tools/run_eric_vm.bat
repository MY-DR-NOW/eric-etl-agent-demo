@echo off
rem Eric on the VM: one run for one check time (08:00 or 12:00). Reads the live audit log and ETL log, never changes them.
rem Usage: run_eric_vm.bat 08:00 [python.exe]   (Task Scheduler runs it at 08:10 and 12:10 as the service account; see docs/vm-install.md)
rem Settings (optional, machine or task environment): ERIC_PYTHON, ERIC_AUDIT_LOG, ERIC_ETL_LOG. Mail is off unless watch\eric_mail.json says "send".
setlocal
pushd "%~dp0.."
set AT=%~1
if "%AT%"=="" set AT=12:00
if not "%~2"=="" set ERIC_PYTHON=%~2
if not defined ERIC_PYTHON set ERIC_PYTHON=python
if not defined ERIC_AUDIT_LOG set ERIC_AUDIT_LOG=C:\ETL_PROJECT\file_audit\events.jsonl
if not defined ERIC_ETL_LOG set ERIC_ETL_LOG=C:\ETL_PROJECT\logs\etl_log.csv
rem Mail settings live outside C:\ERIC so a reinstall keeps them. Missing file = file mode (nothing sent).
if not defined ERIC_MAIL_SETTINGS set ERIC_MAIL_SETTINGS=C:\ERIC_config\eric_mail.json
if not defined ERIC_SHARE_FEED set ERIC_SHARE_FEED=\\10.2.10.25\shares\MY DR NOW Analytics\Amaan\ERIC\audit_feed
if not exist sandbox\logs mkdir sandbox\logs
if not exist sandbox\feed mkdir sandbox\feed
set LOG=sandbox\logs\eric_vm.log
echo %DATE% %TIME% start at=%AT% >> %LOG%
"%ERIC_PYTHON%" tools\extract_load_log.py --source "%ERIC_ETL_LOG%" --out sandbox\feed\loads_latest.jsonl >> %LOG% 2>&1
"%ERIC_PYTHON%" tools\refresh_audit_copy.py --source "%ERIC_AUDIT_LOG%" --stamp-now >> %LOG% 2>&1
"%ERIC_PYTHON%" tools\refresh_audit_copy.py --kind loads --source sandbox\feed\loads_latest.jsonl >> %LOG% 2>&1
rem Publish the copies to the share the laptop reads. A failure here is logged, never fatal to Eric.
copy /Y "%ERIC_AUDIT_LOG%" "%ERIC_SHARE_FEED%\events_latest.jsonl" >> %LOG% 2>&1
copy /Y sandbox\feed\loads_latest.jsonl "%ERIC_SHARE_FEED%\loads_latest.jsonl" >> %LOG% 2>&1
rem The loads stamp (written by extract_load_log.py) must travel with the list, or the laptop's dead-man check calls the list stale.
copy /Y sandbox\feed\loads_latest.copied_at.txt "%ERIC_SHARE_FEED%\loads_latest.copied_at.txt" >> %LOG% 2>&1
"%ERIC_PYTHON%" -c "import datetime;print(datetime.datetime.now().isoformat(timespec='seconds'))" > "%ERIC_SHARE_FEED%\events_latest.copied_at.txt" 2>> %LOG%
"%ERIC_PYTHON%" tools\shadow_day.py --also-yesterday >> %LOG% 2>&1
set ERIC_EXIT=%ERRORLEVEL%
"%ERIC_PYTHON%" tools\morning_brief.py --at %AT% >> %LOG% 2>&1
"%ERIC_PYTHON%" tools\deadman.py --expect-by %AT% --check-tasks >> %LOG% 2>&1
"%ERIC_PYTHON%" tools\eric_today.py --at %AT% >> %LOG% 2>&1
"%ERIC_PYTHON%" tools\send_brief.py --at %AT% >> %LOG% 2>&1
echo %DATE% %TIME% end at=%AT% shadow exit=%ERIC_EXIT% >> %LOG%
popd
endlocal & exit /b %ERIC_EXIT%
