@echo off
REM ===================================================================
REM  One-time setup: creates the project's own Python environment (.venv),
REM  installs dependencies, runs migrations, and creates your admin login.
REM  An existing property-watcher conda env is reused instead, if there is one.
REM
REM  Run this ONCE on a fresh machine (or after deleting the env). After
REM  that, use start_watcher.bat to launch the app day to day.
REM ===================================================================
setlocal
cd /d "%~dp0"

call "%~dp0_env_locate.bat"

if exist "%PYEXE%" (
  echo [i] Using the existing environment:
  echo     %PYEXE%
  echo     Skipping env creation; installing/updating dependencies only.
  goto :install
)

echo [1/4] Creating the project's own environment in .venv ^(python 3.11^)...
REM  py is the Python launcher every python.org install has; -3.11 picks 3.11 even
REM  when a newer Python is the default. Falls back to whatever "python" is.
py -3.11 -m venv "%~dp0.venv"
if errorlevel 1 python -m venv "%~dp0.venv"
if not exist "%~dp0.venv\Scripts\python.exe" (
  echo [!] Could not create .venv. Install Python 3.11 from python.org ^(tick
  echo     "Add python.exe to PATH"^), then re-run this script.
  pause
  exit /b 1
)
set "PYEXE=%~dp0.venv\Scripts\python.exe"
"%PYEXE%" -m pip install --upgrade pip

:install
echo [2/4] Installing dependencies...
REM requirements.lock pins exact versions so every machine gets the same set.
"%PYEXE%" -m pip install -r requirements.lock
if errorlevel 1 (
  echo [!] pip install failed. See the output above.
  pause
  exit /b 1
)

echo [3/4] Running database migrations...
"%PYEXE%" manage.py migrate
if errorlevel 1 (
  echo [!] migrate failed. See the output above.
  pause
  exit /b 1
)

echo [4/4] Create your admin login ^(used for /admin/ and the control panel^).
echo       Already have one? Press Ctrl+C now to skip this step.
"%PYEXE%" manage.py createsuperuser

echo.
echo Setup complete. Run start_watcher.bat to launch the app.
pause
endlocal
