@echo off
REM ===================================================================
REM  Property Watcher launcher (double-click me).
REM  Starts the local web UI in the property-watcher conda env and
REM  opens your browser to the matches page.
REM
REM  First time on this machine? Run setup.bat once first -- it creates
REM  the conda env this file expects.
REM ===================================================================
setlocal
cd /d "%~dp0"

REM Confirmed Miniconda install path for this machine (no need for conda
REM to be on PATH). If you ever move this project to a different machine
REM or Windows username, update this path.
set "PYEXE=C:\Users\Gin\miniconda3\envs\property-watcher\python.exe"

if not exist "%PYEXE%" (
  echo [!] Could not find the 'property-watcher' conda environment.
  echo     Expected: C:\Users\Gin\miniconda3\envs\property-watcher\python.exe
  echo.
  echo     First time on this machine? Run setup.bat once to create it.
  echo     Or create it manually:
  echo        C:\Users\Gin\miniconda3\condabin\conda.bat create -n property-watcher python=3.11 -y
  echo        C:\Users\Gin\miniconda3\envs\property-watcher\python.exe -m pip install -r requirements.txt
  echo.
  pause
  exit /b 1
)

"%PYEXE%" launcher.py
endlocal
