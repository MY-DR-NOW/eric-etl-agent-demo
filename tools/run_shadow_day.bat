@echo off
rem Daily shadow run: take a dated copy of the audit's event log, then judge today's morning. Acts on nothing.
rem Needs the machine-level setting ERIC_AUDIT_SOURCE = full path to the event log (read-only copy). See docs/shadow-runbook.md.
rem Register for about 12:10 daily with the PowerShell cmdlets in docs/scheduling.md. Safe to run by hand.
rem pushd (not cd) so this also works when started from a network (UNC) path, as Task Scheduler does
pushd "%~dp0.."
if not exist sandbox\logs mkdir sandbox\logs
if not defined ERIC_AUDIT_SOURCE (
  echo %DATE% %TIME% ERIC_AUDIT_SOURCE is not set >> sandbox\logs\shadow.log
  popd
  exit /b 2
)
python tools\refresh_audit_copy.py --source "%ERIC_AUDIT_SOURCE%" >> sandbox\logs\shadow.log 2>&1
if defined ERIC_LOADS_SOURCE python tools\refresh_audit_copy.py --kind loads --source "%ERIC_LOADS_SOURCE%" >> sandbox\logs\shadow.log 2>&1
python tools\shadow_day.py --also-yesterday >> sandbox\logs\shadow.log 2>&1
set ERIC_EXIT=%ERRORLEVEL%
python tools\morning_brief.py --at 12:00 >> sandbox\logs\shadow.log 2>&1
python tools\eric_today.py --at 12:00 >> sandbox\logs\shadow.log 2>&1
echo %DATE% %TIME% shadow exit=%ERIC_EXIT% >> sandbox\logs\shadow.log
popd
exit /b %ERIC_EXIT%
