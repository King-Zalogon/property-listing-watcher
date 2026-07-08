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

set "CONDABAT=C:\Users\Gin\miniconda3\condabin\conda.bat"
set "PYEXE=C:\Users\Gin\miniconda3\envs\property-watcher\python.exe"

if not exist "%CONDABAT%" (
  echo [!] Could not find conda at %CONDABAT%
  echo     If Miniconda is installed somewhere else on this machine, edit
  echo     this file's CONDABAT line to match.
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
"%PYEXE%" -m pip install -r requirements.txt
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
