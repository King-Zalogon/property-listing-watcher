@echo off
REM ===================================================================
REM  Checks the cloud for a "Run now" request from the web viewer and
REM  runs a full cycle when there is one (Issue #125). Point a Task
REM  Scheduler trigger repeating every 5 minutes at this file:
REM
REM    (see MANUAL.md section 8: a PowerShell Register-ScheduledTask snippet
REM    with the trigger repeating every 5 minutes and no overlapping runs)
REM
REM  With nothing pending it exits after one small HTTPS call. Logs to
REM  poll.log in the project folder.
REM ===================================================================
setlocal
cd /d "%~dp0"

call "%~dp0_env_locate.bat"

if not exist "%PYEXE%" (
  echo [%date% %time%] property-watcher env not found ^(PYEXE=%PYEXE%^) -- run setup.bat once >> poll.log
  exit /b 1
)

"%PYEXE%" manage.py poll_run_requests >> poll.log 2>&1
endlocal
