"""Issue #167: Django's SECRET_KEY comes from PW_SECRET_KEY, and cloud_check says when the public default is used."""
import importlib
from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from config import settings as project_settings


def test_the_key_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("PW_SECRET_KEY", "  an-unguessable-value  ")
    try:
        assert importlib.reload(project_settings).SECRET_KEY == "an-unguessable-value"
        monkeypatch.delenv("PW_SECRET_KEY")
        assert importlib.reload(project_settings).SECRET_KEY == project_settings.DEV_SECRET_KEY
    finally:
        monkeypatch.undo()
        importlib.reload(project_settings)


@pytest.mark.parametrize("key, expected", [("a-real-key", "PW_SECRET_KEY is set"), (None, "PW_SECRET_KEY is not set")])
def test_cloud_check_reports_the_key(settings, key, expected):
    settings.SECRET_KEY = key or settings.DEV_SECRET_KEY
    out = StringIO()
    try:
        call_command("cloud_check", stdout=out)
    except (CommandError, SystemExit):
        pass                                                   # the Supabase checks fail without a cloud: fine
    assert expected in out.getvalue()
