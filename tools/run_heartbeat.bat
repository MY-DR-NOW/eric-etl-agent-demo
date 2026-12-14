@echo off
rem ERIC heartbeat, run from this computer every 15 minutes by the task that install_heartbeat_task.ps1 registers.
rem The board location comes from ERIC_HEARTBEAT_BOARD (a user setting), so no share path is written into this file.
cd /d "%~dp0.."
if "%ERIC_HEARTBEAT_BOARD%"=="" (
  echo heartbeat: ERIC_HEARTBEAT_BOARD is not set
  exit /b 2
)
python tools\heartbeat.py --board "%ERIC_HEARTBEAT_BOARD%"
