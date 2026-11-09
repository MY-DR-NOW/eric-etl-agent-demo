@echo off
rem Scheduled morning run: one Eric cycle, then deliver alerts, then clean up old outputs.
rem Register with Task Scheduler (see docs/scheduling.md). Safe to run by hand.
rem Exit codes from Eric: 0 ok, 1 a file failed or was refused, 3 crashed, 4 another run is active.
rem pushd (not cd) so this also works when started from a network path (\server\share\...), as Task Scheduler does
pushd "%~dp0.."
if not exist sandbox\logs mkdir sandbox\logs
python -m etl.eric >> sandbox\logs\scheduler.log 2>&1
set ERIC_EXIT=%ERRORLEVEL%
echo %DATE% %TIME% eric exit=%ERIC_EXIT% >> sandbox\logs\scheduler.log
if defined ERIC_ALERT_SPOOL python tools\deliver_alerts.py --spool "%ERIC_ALERT_SPOOL%" >> sandbox\logs\scheduler.log 2>&1
python tools\housekeeping.py --apply >> sandbox\logs\scheduler.log 2>&1
popd
exit /b %ERIC_EXIT%
