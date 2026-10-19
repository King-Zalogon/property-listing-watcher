"""scripts/check.ps1 (the owner's Windows gate) runs what scripts/check.sh runs (Issues #219, #240).

Two drifts were found by reading them: check.ps1's `Get-ChildItem web -Include ...` matched no file,
so `node --check` never ran on Windows, and its pytest lacked check.sh's global random order."""
import re
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
# Continuation lines joined (bash "\", PowerShell "`"), so one command is one line.
SH = (SCRIPTS / "check.sh").read_text(encoding="utf-8").replace("\\\n", " ")
PS1 = (SCRIPTS / "check.ps1").read_text(encoding="utf-8").replace("`\n", " ")


def _pytest_flags(text):
    line = next(line for line in text.splitlines() if "python -m pytest" in line)
    return set(re.findall(r"--[\w-]+", line))


def test_pytest_runs_with_the_same_flags():
    assert _pytest_flags(SH) == _pytest_flags(PS1)
    assert "PW_TEST_ORDER_SEED" in SH and "PW_TEST_ORDER_SEED" in PS1
    assert re.search(r"PW_TEST_ORDER_SEED:-(\d+)", SH).group(1) in PS1      # the same default seed


def test_both_require_the_emulator_and_check_migrations_and_js():
    for text in (SH, PS1):
        assert "PW_REQUIRE_CLOUDSTACK" in text
        assert "makemigrations --check --dry-run" in text
        assert "npm run check" in text and "ruff check ." in text


def test_web_gate_recursively_checks_owned_modules():
    import json
    root = SCRIPTS.parent
    scripts = json.loads((root / "package.json").read_text())["scripts"]
    assert "eslint web" in scripts["lint"]
    assert "tsc -p jsconfig.json" in scripts["types"]
    for command in ("lint", "format:check", "types", "test", "budgets"):
        assert f"npm run {command}" in scripts["check"] or (command == "test" and "npm test" in scripts["check"])


def test_both_take_the_same_screenshots():
    def shots(text):
        return sorted(" ".join(m.split()) for m in re.findall(r"screenshot_ui --strict[^\n]*", text))
    assert len(shots(SH)) == len(shots(PS1)) == 2
    assert shots(SH) == shots(PS1)
