"""The app's version (Issue #180): the ``VERSION`` file plus the commit it was built from.

Shown in the local app (sidebar, ``manage.py version``, ``cloud_check``), recorded by the laptop in the cloud
at every sync, and written by the Vercel build into the viewer (``config.js`` and ``version.json``), so
"which version runs where" is one glance. Bump ``VERSION`` in the promotion PR (integration -> main).
"""
import os
import subprocess
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _git(*args):
    try:
        out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip() if out.returncode == 0 else ""


def _build_info():
    """``key=value`` lines of BUILD_INFO: written next to a copy that has no .git (run_integration.cmd)."""
    info = {}
    try:
        for line in (ROOT / "BUILD_INFO").read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if value.strip():
                info[key.strip()] = value.strip()
    except OSError:
        pass
    return info


@lru_cache(maxsize=1)
def get_version():
    """``{"version", "commit", "branch"}``; commit and branch are "" when unknown."""
    try:
        version = (ROOT / "VERSION").read_text(encoding="utf-8").strip() or "0.0.0"
    except OSError:
        version = "0.0.0"
    info = _build_info()
    commit = os.environ.get("PW_BUILD_COMMIT", "").strip()[:7] or info.get("commit", "")[:7] \
        or _git("rev-parse", "--short=7", "HEAD")
    branch = os.environ.get("PW_BUILD_BRANCH", "").strip() or info.get("branch", "") \
        or _git("branch", "--show-current")
    return {"version": version, "commit": commit, "branch": branch}


def label(info=None):
    """"0.5.0 (64ad320)", or "0.5.0 (98175f8, integration)" off the main branch."""
    info = info or get_version()
    extra = [part for part in (info["commit"], info["branch"] if info["branch"] not in ("", "main") else "") if part]
    return f"{info['version']} ({', '.join(extra)})" if extra else info["version"]
