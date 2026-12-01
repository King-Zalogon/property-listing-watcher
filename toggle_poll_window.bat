@echo off
REM ===================================================================
REM  Hides or shows the console window the "PropertyWatcher poll" task
REM  opens every 5 minutes (Issue #368). Double-click to switch; Windows
REM  asks for administrator permission. Details: scripts\toggle-poll-window.ps1
REM
REM    toggle_poll_window.bat                 switch to the other mode
REM    toggle_poll_window.bat -Mode hidden    or -Mode visible
REM ===================================================================
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\toggle-poll-window.ps1" %*
