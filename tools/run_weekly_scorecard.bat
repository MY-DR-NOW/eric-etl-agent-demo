@echo off
rem ERIC weekly scorecard, run from this computer by the task that install_weekly_task.ps1 registers.
rem The feed folder and the one recipient come from user settings, so no path and no address is written into this file.
cd /d "%~dp0.."
if "%ERIC_FEED_DIR%"=="" (
  echo scorecard: ERIC_FEED_DIR is not set
  exit /b 2
)
if "%ERIC_WEEKLY_TO%"=="" (
  echo scorecard: ERIC_WEEKLY_TO is not set
  exit /b 2
)
python tools\weekly_scorecard.py --feed "%ERIC_FEED_DIR%" --to "%ERIC_WEEKLY_TO%"
