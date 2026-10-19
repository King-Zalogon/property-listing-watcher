@echo off
REM ===================================================================
REM  The canary crawl for Windows Task Scheduler (Issue #250): one catalog page
REM  per enabled site, to notice a redesign between the full runs. Schedule it
REM  every 6 hours (or less often); it skips by itself while a crawl is running.
REM  See docs/DRIFT.md.
REM ===================================================================
setlocal
cd /d "%~dp0"
call "%~dp0_env_locate.bat"

if not exist "%PYEXE%" (
  echo [%date% %time%] property-watcher env not found ^(PYEXE=%PYEXE%^) -- run setup.bat once >> run_watch.log
  exit /b 1
)

"%PYEXE%" manage.py canary >> run_watch.log 2>&1
endlocal
