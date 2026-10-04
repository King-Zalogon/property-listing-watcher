"""Issue #114: a pending migration is reported in one line before anything runs, and a failed save
never leaves a half-written site."""
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.core.management import CommandError, call_command

from watcher.management.commands.add_site import Command as AddSiteCommand
from watcher.management.commands.add_sites_batch import Command as BatchCommand
from watcher.models import Platform, Site, SiteConfig, SiteHealth
from watcher.services import preflight

COMMANDS = [
    ("add_site", ["https://x.example"]),
    ("add_sites_batch", ["--config", "nope.yaml"]),
    ("activate_sites", []),
    ("run_watch", []),
    ("cycle", ["--no-cloud"]),
    ("sync_agencies", []),
    ("sync_roster", []),
    ("approve_candidate", ["1"]),
]


@pytest.mark.django_db
def test_a_migrated_database_passes():
    preflight.require_migrated()


def _pending():
    migration = SimpleNamespace(app_label="watcher", name="0099_new_thing")
    return patch("watcher.services.preflight.MigrationExecutor.migration_plan",
                 return_value=[(migration, False)])


@pytest.mark.django_db
def test_pending_migrations_raise_a_one_line_instruction():
    with _pending(), pytest.raises(CommandError, match=r"1 database migration\(s\) are not applied yet "
                                                       r"\(watcher\.0099_new_thing\). Run `python manage.py migrate`"):
        preflight.require_migrated()


@pytest.mark.django_db
@pytest.mark.parametrize("name,args", COMMANDS)
def test_every_crawling_command_refuses_to_start_on_pending_migrations(name, args):
    with _pending(), pytest.raises(CommandError, match="python manage.py migrate"):
        call_command(name, *args, stdout=StringIO(), stderr=StringIO())


@pytest.mark.django_db
@pytest.mark.parametrize("command,call", [
    (AddSiteCommand, lambda c, site: c._persist(site, None, None, enabled=True)),
    (BatchCommand, lambda c, site: c._persist(site, None, None, None)),
])
def test_a_failure_while_saving_leaves_no_half_written_site(command, call):
    site = Site(name="Half", base_url="https://half.example", platform=Platform.OTHER)
    with patch("watcher.models.SiteHealth.objects.get_or_create", side_effect=RuntimeError("no such column")):
        with pytest.raises(RuntimeError):
            call(command(), site)
    assert not Site.objects.filter(base_url="https://half.example").exists()
    assert not SiteHealth.objects.exists() and not SiteConfig.objects.exists()

