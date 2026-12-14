@echo off
rem Eric ETL Pulse on the VM: one look at every ETL process. Task Scheduler runs it every 15 minutes as the service account.
rem Reads the ETL's own files (log, lock, poller, gate state, audit, downloader logs); never changes them. See docs/vm-install.md.
rem Usage: run_eric_pulse.bat [python.exe]
setlocal
pushd "%~dp0.."
if not "%~1"=="" set ERIC_PYTHON=%~1
if not defined ERIC_PYTHON set ERIC_PYTHON=python
if not defined ERIC_MAIL_SETTINGS set ERIC_MAIL_SETTINGS=C:\ERIC_config\eric_mail.json
if not defined ERIC_SHARE_FEED set ERIC_SHARE_FEED=\\10.2.10.25\shares\MY DR NOW Analytics\Amaan\ERIC\audit_feed
if not exist sandbox\logs mkdir sandbox\logs
set LOG=sandbox\logs\eric_pulse.log
rem --publish-feed also copies the team feed (five named files and the static team page) to a "feed" folder inside the share folder.
rem Optional: set ERIC_STORAGE_DIR (a system setting) to the storage monitor's folder of summary_<date>.eml files to show storage headroom.
"%ERIC_PYTHON%" tools\pulse.py --publish "%ERIC_SHARE_FEED%" --publish-feed >> %LOG% 2>&1
set ERIC_EXIT=%ERRORLEVEL%
popd
rem Exit 1 (problems open) is a normal result for the pulse; only 2 (could not run) is reported to Task Scheduler as a failure.
if "%ERIC_EXIT%"=="1" set ERIC_EXIT=0
endlocal & exit /b %ERIC_EXIT%
