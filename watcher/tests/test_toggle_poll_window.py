"""toggle_poll_window.bat (Issue #368): hides or shows the poll task's console window. The PowerShell itself runs only
on the owner's Windows laptop; these checks keep the launcher, the script and the manual pointing at the same task."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BAT = (ROOT / "toggle_poll_window.bat").read_text(encoding="utf-8")
PS1 = (ROOT / "scripts" / "toggle-poll-window.ps1").read_text(encoding="utf-8")
MANUAL = (ROOT / "MANUAL.md").read_text(encoding="utf-8")


def test_the_launcher_runs_the_script_with_its_arguments():
    assert r'-ExecutionPolicy Bypass -File "%~dp0scripts\toggle-poll-window.ps1" %*' in BAT


def test_the_script_changes_the_task_the_manual_registers():
    task = re.search(r'^\$TaskName = "([^"]+)"$', PS1, re.M).group(1)
    assert f'Register-ScheduledTask -TaskName "{task}"' in MANUAL
    assert "toggle_poll_window.bat" in MANUAL


def test_hidden_is_s4u_visible_is_interactive_and_it_elevates_itself():
    assert '$logon = if ($Mode -eq "hidden") { "S4U" } else { "Interactive" }' in PS1
    assert "-Verb RunAs" in PS1 and "IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)" in PS1
    # The task keeps its own user: an elevated administrator account may not be the owner's.
    assert "-UserId $task.Principal.UserId" in PS1
    assert 'ValidateSet("toggle", "hidden", "visible")' in PS1
