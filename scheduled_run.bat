@echo off
REM ===================================================================
REM  The scheduled cycle for Windows Task Scheduler: pull web triage, crawl,
REM  push to Supabase. The laptop's db.sqlite3 is the database.
REM
REM  It no longer uses --shared-state (2026-10-10): with GitHub Actions retired
REM  the laptop is the only runner, and restoring the cloud checkpoint at every
REM  run wiped whatever was done by hand between two runs (duplicate decisions,
REM  geocoding). See docs/SETUP_CLOUD.md.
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

"%PYEXE%" manage.py cycle --trigger scheduled >> run_watch.log 2>&1
endlocal
