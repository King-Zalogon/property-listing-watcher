@echo off
REM ===================================================================
REM  Shared helper: locates this machine's conda/miniconda installation
REM  and the property-watcher env's python.exe. Sourced (via `call`) by
REM  setup.bat, start_watcher.bat, and scheduled_run.bat -- do not run
REM  this file directly.
REM
REM  On success sets CONDABAT and PYEXE and exits 0.
REM  On failure clears both and exits 1 -- the caller prints its own
REM  error with next steps.
REM
REM  If auto-detection below doesn't find your install, set the base
REM  directory on the line marked below. That's the ONE line to edit
REM  per machine if this ever fails to auto-detect.
REM ===================================================================

REM --- Machine-specific override (leave blank unless auto-detect fails) ---
REM   set "MINICONDA_BASE_OVERRIDE=D:\tools\miniconda3"
set "MINICONDA_BASE_OVERRIDE="

if not "%MINICONDA_BASE_OVERRIDE%"=="" (
  set "CONDA_BASE=%MINICONDA_BASE_OVERRIDE%"
  goto :found
)

for %%B in (
  "%USERPROFILE%\miniconda3"
  "%USERPROFILE%\anaconda3"
  "%LOCALAPPDATA%\miniconda3"
  "%LOCALAPPDATA%\anaconda3"
  "%ProgramData%\miniconda3"
  "%ProgramData%\anaconda3"
) do (
  if exist "%%~B\condabin\conda.bat" (
    set "CONDA_BASE=%%~B"
    goto :found
  )
)

REM Last resort: conda already on PATH -- ask it where its base install is.
where conda.bat >nul 2>nul
if not errorlevel 1 (
  for /f "delims=" %%C in ('conda info --base 2^>nul') do set "CONDA_BASE=%%C"
  if defined CONDA_BASE if exist "%CONDA_BASE%\condabin\conda.bat" goto :found
)

set "CONDA_BASE="
goto :notfound

:found
set "CONDABAT=%CONDA_BASE%\condabin\conda.bat"
set "PYEXE=%CONDA_BASE%\envs\property-watcher\python.exe"
exit /b 0

:notfound
set "CONDABAT="
set "PYEXE="
exit /b 1
