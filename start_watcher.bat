@echo off
REM ===================================================================
REM  Property Watcher launcher (double-click me).
REM  Starts the local web UI in the property-watcher conda env and
REM  opens your browser to the matches page.
REM ===================================================================
setlocal
cd /d "%~dp0"

REM Find the conda env's python (no need for conda to be on PATH).
set "PYEXE=%USERPROFILE%\anaconda3\envs\property-watcher\python.exe"
if not exist "%PYEXE%" set "PYEXE=%USERPROFILE%\Anaconda3\envs\property-watcher\python.exe"
if not exist "%PYEXE%" set "PYEXE=%USERPROFILE%\miniconda3\envs\property-watcher\python.exe"

if not exist "%PYEXE%" (
  echo [!] Could not find the 'property-watcher' conda environment.
  echo     Expected: %%USERPROFILE%%\anaconda3\envs\property-watcher\python.exe
  echo.
  echo     Create it once with:
  echo        conda create -n property-watcher python=3.11 -y
  echo        conda activate property-watcher
  echo        pip install -r requirements.txt
  echo.
  pause
  exit /b 1
)

"%PYEXE%" launcher.py
endlocal
