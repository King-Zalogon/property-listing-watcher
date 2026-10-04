@echo off
REM ===================================================================
REM  One-time setup: creates the property-watcher conda env, installs
REM  dependencies, runs migrations, and creates your admin login.
REM
REM  Run this ONCE on a fresh machine (or after deleting the env). After
REM  that, use start_watcher.bat to launch the app day to day.
REM ===================================================================
setlocal
cd /d "%~dp0"

call "%~dp0_env_locate.bat"
if errorlevel 1 (
  echo [!] Could not auto-detect a Miniconda/Anaconda install on this machine.
  echo     Edit the MINICONDA_BASE_OVERRIDE line near the top of _env_locate.bat
  echo     to point at your install's base directory ^(the folder containing
  echo     condabin\conda.bat^), then re-run this script.
  pause
  exit /b 1
)

if exist "%PYEXE%" (
  echo [i] The 'property-watcher' conda env already exists at:
  echo     %PYEXE%
  echo     Skipping env creation; installing/updating dependencies only.
) else (
  echo [1/4] Creating the 'property-watcher' conda environment ^(python 3.11^)...
  call "%CONDABAT%" create -n property-watcher python=3.11 -y
  if errorlevel 1 (
    echo [!] conda create failed. See the output above.
    pause
    exit /b 1
  )
)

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
