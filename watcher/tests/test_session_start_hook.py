"""The cloud session-start hook: local no-op, and a failed step can't skip the rest (#52)."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[2] / ".claude" / "hooks" / "session-start.sh"
pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or not shutil.which("bash"), reason="bash hook"
)


def _stub(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(0o755)


def _run(tmp_path, *, pip_ok, npm_ok=True, postgrest_ok=True, chromium=True, remote="true"):
    proj = tmp_path / "proj"
    bin_dir = tmp_path / "bin"
    browsers = tmp_path / "browsers"
    (proj / "requirements-dev.lock").parent.mkdir(parents=True, exist_ok=True)
    (proj / "requirements-dev.lock").write_text("")
    _stub(bin_dir / "pip", f"echo \"$@\" > '{tmp_path}/pip_args'\nexit {0 if pip_ok else 1}\n")
    _stub(bin_dir / "npm", f"echo \"$@\" > '{tmp_path}/npm_args'\nexit {0 if npm_ok else 1}\n")
    _stub(
        proj / "scripts" / "get-postgrest.sh",
        "mkdir -p .tools && touch .tools/postgrest && chmod +x .tools/postgrest\n"
        if postgrest_ok
        else "exit 1\n",
    )
    if chromium:
        _stub(browsers / "chromium", "")
    env_file = tmp_path / "envfile"
    env_file.write_text("")
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "CLAUDE_PROJECT_DIR": str(proj),
        "CLAUDE_ENV_FILE": str(env_file),
        "PLAYWRIGHT_BROWSERS_PATH": str(browsers),
    }
    if remote is not None:
        env["CLAUDE_CODE_REMOTE"] = remote
    res = subprocess.run(["bash", str(HOOK)], env=env, capture_output=True, text=True)
    return res, proj, env_file, tmp_path / "pip_args"


def test_noop_outside_the_cloud(tmp_path):
    res, proj, env_file, pip_args = _run(tmp_path, pip_ok=True, remote=None)
    assert res.returncode == 0
    assert not pip_args.exists() and not (proj / ".tools").exists()
    assert not (tmp_path / "npm_args").exists()
    assert env_file.read_text() == ""


def test_happy_path(tmp_path):
    res, proj, env_file, pip_args = _run(tmp_path, pip_ok=True)
    assert res.returncode == 0, res.stderr
    # Debian's packaging has no RECORD file; pip must be told to install over it.
    assert "--ignore-installed packaging" in pip_args.read_text()
    assert (tmp_path / "npm_args").read_text().strip() == "ci --no-audit --no-fund"
    assert (proj / ".tools" / "postgrest").exists()
    assert f"PW_CHROMIUM_EXECUTABLE={tmp_path / 'browsers' / 'chromium'}" in env_file.read_text()


def test_failed_install_still_runs_later_steps_and_fails_loudly(tmp_path):
    res, proj, env_file, _ = _run(tmp_path, pip_ok=False)
    assert res.returncode != 0
    assert "pip install" in res.stderr and "FAILED" in res.stderr
    assert (proj / ".tools" / "postgrest").exists()
    assert "PW_CHROMIUM_EXECUTABLE=" in env_file.read_text()


def test_missing_postgrest_or_chromium_is_reported(tmp_path):
    res, _, env_file, _ = _run(tmp_path, pip_ok=True, postgrest_ok=False, chromium=False)
    assert res.returncode != 0
    assert "get-postgrest.sh" in res.stderr
    assert ".tools/postgrest missing" in res.stderr
    assert "PW_CHROMIUM_EXECUTABLE not set" in res.stderr
    assert env_file.read_text() == ""


def test_failed_web_install_still_runs_later_steps_and_fails_loudly(tmp_path):
    res, proj, env_file, _ = _run(tmp_path, pip_ok=True, npm_ok=False)
    assert res.returncode != 0
    assert "npm ci FAILED" in res.stderr
    assert (proj / ".tools" / "postgrest").exists()
    assert "PW_CHROMIUM_EXECUTABLE=" in env_file.read_text()
