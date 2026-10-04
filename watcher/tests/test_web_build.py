"""web/build-config.mjs (the Vercel build step)."""
import base64
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[2] / "web"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def _key(role):
    body = base64.urlsafe_b64encode(json.dumps({"role": role}).encode()).decode().rstrip("=")
    return f"x.{body}.y"


def _build(tmp_path, env):
    shutil.copy(WEB / "build-config.mjs", tmp_path / "build-config.mjs")
    # A clean env (no inherited SUPABASE_* vars), node by absolute path. On Windows
    # Node aborts (CSPRNG assertion) without SystemRoot, so that one is passed through.
    clean = {k: os.environ[k] for k in ("SystemRoot",) if k in os.environ}
    return subprocess.run([shutil.which("node"), str(tmp_path / "build-config.mjs")], env={**clean, **env},
                          capture_output=True, text=True, cwd=tmp_path)


def test_writes_config(tmp_path):
    out = _build(tmp_path, {"SUPABASE_URL": "https://abc.supabase.co/", "SUPABASE_ANON_KEY": _key("anon")})
    assert out.returncode == 0, out.stderr
    config = (tmp_path / "config.js").read_text()
    assert '"supabaseUrl": "https://abc.supabase.co"' in config.replace('":"', '": "')


def test_refuses_service_role_key(tmp_path):
    out = _build(tmp_path, {"SUPABASE_URL": "https://abc.supabase.co", "SUPABASE_ANON_KEY": _key("service_role")})
    assert out.returncode == 1 and "service_role" in out.stderr
    assert not (tmp_path / "config.js").exists()


def test_requires_env(tmp_path):
    assert _build(tmp_path, {}).returncode == 1


def test_refuses_new_style_secret_key(tmp_path):
    out = _build(tmp_path, {"SUPABASE_URL": "https://abc.supabase.co", "SUPABASE_ANON_KEY": "sb_secret_abc"})
    assert out.returncode == 1


def test_accepts_publishable_key(tmp_path):
    out = _build(tmp_path, {"SUPABASE_URL": "https://abc.supabase.co", "SUPABASE_ANON_KEY": "sb_publishable_abc"})
    assert out.returncode == 0, out.stderr


def test_vercel_skips_builds_that_do_not_touch_the_viewer():
    """Issue #133: the free plan rate-limits builds, so only web/ or vercel.json changes deploy."""
    config = json.loads((WEB.parent / "vercel.json").read_text(encoding="utf-8"))
    assert config["ignoreCommand"] == "git diff --quiet HEAD^ HEAD -- web vercel.json"
    assert config["buildCommand"] == "node web/build-config.mjs" and config["outputDirectory"] == "web"
    assert any(h["source"] == "/(.*)" for h in config["headers"])        # the security headers are intact
