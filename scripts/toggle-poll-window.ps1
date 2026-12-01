# Hide or show the console window the "PropertyWatcher poll" task opens every 5 minutes (Issue #368).
#
# Hidden = the task runs "whether the user is logged on or not" (logon type S4U: as you, with no stored password,
# in the background); visible = it runs in your desktop session (Interactive) as registered in MANUAL section 8.
# Changing a task's logon type needs an administrator, so the script asks for it (UAC) when it lacks it.
# Only the poll task is changed: the crawl tasks stay interactive, so their Windows toast alerts still show.
#
#   toggle_poll_window.bat                 # switch to the other mode
#   toggle_poll_window.bat -Mode hidden    # or: -Mode visible
param([ValidateSet("toggle", "hidden", "visible")][string]$Mode = "toggle")

$ErrorActionPreference = "Stop"
$TaskName = "PropertyWatcher poll"

$me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  # Relaunch elevated; this window ends here and the elevated one reports.
  Start-Process powershell -Verb RunAs -ArgumentList @(
    "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"", "-Mode", $Mode)
  exit 0
}

try {
  $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
  if (-not $task) {
    Write-Host "There is no task named '$TaskName'. Register it first (MANUAL.md, section 8)." -ForegroundColor Yellow
    Read-Host "Press Enter to close"
    exit 1
  }
  $isHidden = $task.Principal.LogonType -eq "S4U"
  if ($Mode -eq "toggle") { $Mode = if ($isHidden) { "visible" } else { "hidden" } }
  $logon = if ($Mode -eq "hidden") { "S4U" } else { "Interactive" }
  # The task's own user, not the elevated one (an administrator account may differ from yours).
  $principal = New-ScheduledTaskPrincipal -UserId $task.Principal.UserId -LogonType $logon -RunLevel Limited
  Set-ScheduledTask -TaskName $TaskName -Principal $principal | Out-Null

  $now = (Get-ScheduledTask -TaskName $TaskName).Principal.LogonType
  if ($now -eq "S4U") {
    Write-Host "'$TaskName' now runs in the background: no window every 5 minutes." -ForegroundColor Green
  } else {
    Write-Host "'$TaskName' now runs in your session: its window shows every 5 minutes." -ForegroundColor Green
  }
  Write-Host "Run toggle_poll_window.bat again to switch back."
} catch {
  Write-Host "Could not change '$TaskName': $($_.Exception.Message)" -ForegroundColor Red
}
Read-Host "Press Enter to close"
