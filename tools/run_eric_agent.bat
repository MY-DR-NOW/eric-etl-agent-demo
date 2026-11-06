@echo off
rem Run Eric headless (strict allow-list guard on). Needs the Claude Code CLI on PATH.
rem Run from anywhere: the script moves to the project folder first.
cd /d "%~dp0.."
set ERIC_AGENT_STRICT=1
claude -p "Use the eric agent to run the morning ETL and give me the morning report."
