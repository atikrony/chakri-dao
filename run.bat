@echo off
rem Double-click to search for jobs. The report opens in your browser when done.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo First run: setting up...
  python -m venv .venv || goto :err
  ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt || goto :err
)
".venv\Scripts\python.exe" -m chakrikhuji --open %*
echo.
pause
exit /b 0
:err
echo Setup failed. Make sure Python 3.11+ is installed.
pause
exit /b 1
