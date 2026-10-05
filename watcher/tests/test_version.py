"""Issue #180: the app version (VERSION file + commit), where it is shown and how it is recorded."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from django.core.management import call_command

from watcher import version as version_module
from watcher.cloud.sync import SyncReport, push

from .test_criteria_sync import FakeCloud

REPO = Path(__file__).resolve().parents[2]
WEB = REPO / "web"


@pytest.fixture(autouse=True)
def fresh_cache():
    version_module.get_version.cache_clear()
    yield
    version_module.get_version.cache_clear()


def test_the_version_file_is_a_semver():
    assert re.fullmatch(r"\d+\.\d+\.\d+", (REPO / "VERSION").read_text().strip())


def test_the_version_is_the_file_plus_the_commit_from_the_environment(monkeypatch):
    monkeypatch.setenv("PW_BUILD_COMMIT", "0123456789abcdef")
    monkeypatch.setenv("PW_BUILD_BRANCH", "integration")
    info = version_module.get_version()
    assert info["version"] == (REPO / "VERSION").read_text().strip()
    assert (info["commit"], info["branch"]) == ("0123456", "integration")
    assert version_module.label(info) == f"{info['version']} (0123456, integration)"


def test_main_is_not_repeated_in_the_label():
    assert version_module.label({"version": "1.2.3", "commit": "abc1234", "branch": "main"}) == "1.2.3 (abc1234)"
    assert version_module.label({"version": "1.2.3", "commit": "", "branch": ""}) == "1.2.3"


def test_a_copy_without_git_reads_build_info(monkeypatch, tmp_path):
    (tmp_path / "VERSION").write_text("2.0.1\n")
    (tmp_path / "BUILD_INFO").write_text("commit=98175f8aaaa\nbranch=integration\n")
    monkeypatch.setattr(version_module, "ROOT", tmp_path)
    monkeypatch.delenv("PW_BUILD_COMMIT", raising=False)
    monkeypatch.delenv("PW_BUILD_BRANCH", raising=False)
    assert version_module.get_version() == {"version": "2.0.1", "commit": "98175f8", "branch": "integration"}


def test_a_missing_version_file_and_no_git_do_not_crash(monkeypatch, tmp_path):
    monkeypatch.setattr(version_module, "ROOT", tmp_path)
    monkeypatch.delenv("PW_BUILD_COMMIT", raising=False)
    monkeypatch.delenv("PW_BUILD_BRANCH", raising=False)
    monkeypatch.setattr(version_module, "_git", lambda *a: "")
    assert version_module.get_version() == {"version": "0.0.0", "commit": "", "branch": ""}


def test_the_command_prints_the_version(capsys, monkeypatch):
    monkeypatch.setenv("PW_BUILD_COMMIT", "abc1234")
    call_command("app_version")
    assert re.search(r"Property Watcher \d+\.\d+\.\d+ \(abc1234", capsys.readouterr().out)
    version_module.get_version.cache_clear()
    call_command("app_version", "--json")
    assert json.loads(capsys.readouterr().out)["commit"] == "abc1234"


def test_the_local_sidebar_shows_it(admin_client, monkeypatch):
    monkeypatch.setenv("PW_BUILD_COMMIT", "abc1234")
    html = admin_client.get("/").content.decode()
    assert 'id="app-version"' in html and re.search(r"v\d+\.\d+\.\d+ \(abc1234", html)


def test_every_push_records_the_version_and_where_it_ran(db, monkeypatch, settings):
    settings.WATCHER = {**settings.WATCHER, "OWNER_EMAIL": "owner@example.com", "VIEWER_EMAILS": []}
    monkeypatch.setenv("PW_BUILD_COMMIT", "abc1234")
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    cloud = FakeCloud()
    push(cloud, SyncReport())
    recorded = json.loads(cloud.tables["sync_meta"]["app_version"]["value"])
    assert recorded["version"] == (REPO / "VERSION").read_text().strip()
    assert (recorded["commit"], recorded["where"]) == ("abc1234", "laptop")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    push(cloud, SyncReport())
    assert json.loads(cloud.tables["sync_meta"]["app_version"]["value"])["where"] == "hosted"


# -- the Vercel build writes the version into the viewer ----------------------------------------------

pytestmark_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


@pytestmark_node
def test_the_build_writes_the_version_and_the_commit_vercel_built(tmp_path):
    (tmp_path / "web").mkdir()
    shutil.copy(WEB / "build-config.mjs", tmp_path / "web" / "build-config.mjs")
    (tmp_path / "VERSION").write_text("3.4.5\n")
    env = {"SUPABASE_URL": "https://abc.supabase.co", "SUPABASE_ANON_KEY": "x.eyJyb2xlIjoiYW5vbiJ9.y",
           "VERCEL_GIT_COMMIT_SHA": "64ad32022df6fa2ceb5f73653ef5cbba03d2840d", "VERCEL_GIT_COMMIT_REF": "main",
           "VERCEL_ENV": "production"}
    import os
    clean = {k: os.environ[k] for k in ("SystemRoot",) if k in os.environ}
    out = subprocess.run([shutil.which("node"), str(tmp_path / "web" / "build-config.mjs")], env={**clean, **env},
                         capture_output=True, text=True, cwd=tmp_path)
    assert out.returncode == 0, out.stderr
    config = (tmp_path / "web" / "config.js").read_text()
    assert '"build"' in config and '"version":"3.4.5"' in config and '"commit":"64ad320"' in config
    published = json.loads((tmp_path / "web" / "version.json").read_text())
    assert (published["version"], published["commit"], published["branch"], published["env"]) == (
        "3.4.5", "64ad320", "main", "production")
    assert "builtAt" in published
