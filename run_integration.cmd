@echo off
REM ===================================================================
REM  Run the INTEGRATION version of Property Watcher, whatever branch
REM  this checkout is on (double-click me, or run from a terminal).
REM
REM  This file is in .gitignore, so it is never tracked: switching
REM  branches neither removes nor changes it.
REM
REM  What it does each time:
REM    1. git fetch, then unpacks origin/integration into .\.integration\app
REM       (a plain copy of the files: it touches no branch, no worktree and
REM       none of your working files).
REM    2. Copies your .env there (secrets stay local, both are gitignored).
REM    3. Starts the app from that copy on http://127.0.0.1:8000/ with
REM       its OWN database (.\db.integration.sqlite3), copied once from
REM       your real db.sqlite3, so integration migrations and test data
REM       never touch the real database.
REM
REM  Usage:
REM    run_integration.cmd          use the integration DB copy (made on first run)
REM    run_integration.cmd fresh    re-copy db.sqlite3 over the integration DB first
REM    run_integration.cmd real     use the REAL db.sqlite3 (applies integration
REM                                 migrations to it! only when you mean it)
REM
REM  Notes: the port is the same as start_watcher.bat, so stop that one first.
REM  Do not run crawls from both copies at once (each has its own crawl.lock).
REM ===================================================================
setlocal
set "HERE=%~dp0"
if "%HERE:~-1%"=="\" set "HERE=%HERE:~0,-1%"
set "COPY=%HERE%\.integration\app"
set "MODE=%~1"

call "%HERE%\_env_locate.bat"
if not exist "%PYEXE%" (
  echo [!] Could not find the 'property-watcher' conda environment. Run setup.bat first.
  pause
  exit /b 1
)

cd /d "%HERE%"
echo Fetching origin/integration...
git fetch origin integration
if errorlevel 1 (
  echo [!] git fetch failed ^(offline?^). Using the last fetched origin/integration.
)
git rev-parse --verify --quiet origin/integration >nul
if errorlevel 1 (
  echo [!] origin/integration does not exist locally. Nothing to run.
  pause
  exit /b 1
)

if exist "%COPY%" rmdir /s /q "%COPY%"
mkdir "%COPY%"
git archive origin/integration | tar -x -C "%COPY%"
if errorlevel 1 (
  echo [!] Could not unpack origin/integration.
  pause
  exit /b 1
)
for /f %%C in ('git rev-parse --short origin/integration') do set "COMMIT=%%C"
echo Integration commit: %COMMIT%
(echo commit=%COMMIT%& echo branch=integration)> "%COPY%\BUILD_INFO"

if exist "%HERE%\.env" copy /y "%HERE%\.env" "%COPY%\.env" >nul

if /i "%MODE%"=="real" goto :realdb
set "PW_DB_PATH=%HERE%\db.integration.sqlite3"
if /i "%MODE%"=="fresh" if exist "%PW_DB_PATH%" del /q "%PW_DB_PATH%"
if exist "%PW_DB_PATH%" goto :dbready
if not exist "%HERE%\db.sqlite3" goto :dbready
echo Copying db.sqlite3 to db.integration.sqlite3...
copy /y "%HERE%\db.sqlite3" "%PW_DB_PATH%" >nul
goto :dbready

:realdb
set "PW_DB_PATH=%HERE%\db.sqlite3"
echo [!] Using the REAL database: integration migrations will be applied to it.

:dbready
cd /d "%COPY%"
echo Applying migrations to %PW_DB_PATH% ...
"%PYEXE%" manage.py migrate --noinput
if errorlevel 1 (
  echo [!] migrate failed.
  pause
  exit /b 1
)

echo Starting the integration version ^(%COMMIT%^). Close this window or press Ctrl+C to stop.
"%PYEXE%" launcher.py
endlocal
