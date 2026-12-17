@echo off
rem Eric daily row counts on the VM (counts only): SFTP files, ETL registry, ETL audit and the PROD table, every evening.
rem Task Scheduler runs it at 12:00 as the service account, with restarts on failure; see docs/row-counts.md.
rem It does nothing unless C:\ERIC_config\row_counts.json says "enabled": true. Nothing in the ETL is changed.
rem Usage: run_row_counts.bat [python.exe]
setlocal
pushd "%~dp0.."
if not "%~1"=="" set ERIC_PYTHON=%~1
if not defined ERIC_PYTHON set ERIC_PYTHON=python
if not defined ERIC_MAIL_SETTINGS set ERIC_MAIL_SETTINGS=C:\ERIC_config\eric_mail.json
if not defined ERIC_ROWCOUNT_CONFIG set ERIC_ROWCOUNT_CONFIG=C:\ERIC_config\row_counts.json
if not exist sandbox\logs mkdir sandbox\logs
set LOG=sandbox\logs\row_counts.log
echo %DATE% %TIME% start >> %LOG%
"%ERIC_PYTHON%" tools\run_row_counts.py >> %LOG% 2>&1
set ERIC_EXIT=%ERRORLEVEL%
echo %DATE% %TIME% end exit=%ERIC_EXIT% >> %LOG%
popd
rem Exit 1 (a table does not match, and the mail says which) is a normal result, not a task failure. Only 2 (could not run) is
rem reported to Task Scheduler, which then restarts the run.
if "%ERIC_EXIT%"=="1" set ERIC_EXIT=0
endlocal & exit /b %ERIC_EXIT%
