@echo off
REM ===================================================================
REM  Unattended crawl for Windows Task Scheduler (point a daily/8-hourly
REM  trigger at this file). Logs to run_watch.log in the project folder.
REM ===================================================================
setlocal
cd /d "%~dp0"

set "PYEXE=%USERPROFILE%\anaconda3\envs\property-watcher\python.exe"
if not exist "%PYEXE%" set "PYEXE=%USERPROFILE%\Anaconda3\envs\property-watcher\python.exe"
if not exist "%PYEXE%" set "PYEXE=%USERPROFILE%\miniconda3\envs\property-watcher\python.exe"

if not exist "%PYEXE%" (
  echo [%date% %time%] property-watcher env not found >> run_watch.log
  exit /b 1
)

"%PYEXE%" manage.py run_watch >> run_watch.log 2>&1
endlocal
