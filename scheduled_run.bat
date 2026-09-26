@echo off
REM ===================================================================
REM  Unattended crawl for Windows Task Scheduler (point a daily/8-hourly
REM  trigger at this file). Logs to run_watch.log in the project folder.
REM ===================================================================
setlocal
cd /d "%~dp0"

REM Auto-detects this machine's Miniconda/Anaconda install (see
REM _env_locate.bat -- edit its MINICONDA_BASE_OVERRIDE line if
REM auto-detection ever fails on a given machine). If the project folder
REM moves, re-point the Task Scheduler trigger at the new location too.
call "%~dp0_env_locate.bat"

if not exist "%PYEXE%" (
  echo [%date% %time%] property-watcher env not found ^(PYEXE=%PYEXE%^) -- run setup.bat once >> run_watch.log
  exit /b 1
)

"%PYEXE%" manage.py run_watch --trigger scheduled >> run_watch.log 2>&1
endlocal
