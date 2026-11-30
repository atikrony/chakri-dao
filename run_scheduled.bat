@echo off
rem Used by Windows Task Scheduler: runs quietly, writes output\latest.html and a log.
cd /d "%~dp0"
".venv\Scripts\python.exe" -m chakrikhuji > "output\last_run_log.txt" 2>&1
