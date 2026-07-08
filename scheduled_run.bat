@echo off
REM ===================================================================
REM  Unattended crawl for Windows Task Scheduler (point a daily/8-hourly
REM  trigger at this file). Logs to run_watch.log in the project folder.
REM ===================================================================
setlocal
cd /d "%~dp0"

REM Confirmed Miniconda install path for this machine. If you ever move
REM this project to a different machine or Windows username, update this
REM path (and re-point the Task Scheduler trigger if the folder moved too).
set "PYEXE=C:\Users\Gin\miniconda3\envs\property-watcher\python.exe"

if not exist "%PYEXE%" (
  echo [%date% %time%] property-watcher env not found at %PYEXE% -- run setup.bat once >> run_watch.log
  exit /b 1
)

"%PYEXE%" manage.py run_watch >> run_watch.log 2>&1
endlocal
