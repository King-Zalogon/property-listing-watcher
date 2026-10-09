@echo off
REM ===================================================================
REM  Property Watcher launcher (double-click me).
REM  Starts the local web UI in the project's .venv (or conda env) and
REM  opens your browser to the matches page.
REM
REM  First time on this machine? Run setup.bat once first -- it creates
REM  the .venv this file expects.
REM ===================================================================
setlocal
cd /d "%~dp0"

REM Auto-detects this machine's Miniconda/Anaconda install (see
REM _env_locate.bat -- edit its MINICONDA_BASE_OVERRIDE line if
REM auto-detection ever fails on a given machine).
call "%~dp0_env_locate.bat"

if not exist "%PYEXE%" (
  echo [!] Could not find the project's Python environment ^(.venv, or the
  echo     'property-watcher' conda env^).
  if defined PYEXE (
    echo     Expected: %PYEXE%
  ) else (
    echo     Could not even auto-detect a Miniconda/Anaconda install on this
    echo     machine. Edit MINICONDA_BASE_OVERRIDE in _env_locate.bat.
  )
  echo.
  echo     First time on this machine? Run setup.bat once to create it.
  echo.
  pause
  exit /b 1
)

"%PYEXE%" launcher.py
endlocal
