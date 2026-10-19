"""Compliance register and takedown (Issue #251)."""
from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from watcher.models import Geocode, Listing, Observation, Property, Site, SiteCompliance
from watcher.services import compliance
from watcher.services.compliance import register_rows, takedown

UA = "PropertyWatcher/0.1"


def _site(name, **kw):
    return Site.objects.create(name=name, base_url=f"https://{name.lower()}.test", **kw)


def _listing(site, pid, block="avenida monroe 5100", prop=None):
    return Listing.objects.create(
        site=site, publication_id=pid, canonical_url=f"{site.base_url}/p/{pid}", operation_type="sale",
        neighborhood="Villa Urquiza", address_block=block, address_block_key=block, property=prop)


@pytest.mark.django_db
def test_register_says_what_robots_decided_and_whether_the_review_is_current():
    now = timezone.now()
    open_site = _site("Open", robots_checked_at=now, robots_body="")
    _site("Delayed", robots_checked_at=now, robots_body="User-agent: *\nCrawl-delay: 15\n")
    _site("Fresh")
    stale = _site("Stale")
    SiteCompliance.objects.create(site=open_site, last_reviewed_at=now, terms_notes="Public listings; no ban on automation.")
    SiteCompliance.objects.create(site=stale, last_reviewed_at=now - timedelta(days=400))
    off = _site("Off", enabled=False)
    rows = {r["site"]: r for r in register_rows(UA, now=now)}
    assert rows["Open"]["robots"] == "allow-all" and rows["Open"]["status"] == "reviewed"
    assert rows["Delayed"]["robots"] == "rules" and rows["Delayed"]["crawl_delay"] == 15
    assert rows["Delayed"]["status"] == "never reviewed"
    assert rows["Fresh"]["robots"] == "unchecked"
    assert rows["Stale"]["status"] == "review overdue"
    assert rows["Off"]["status"] == "disabled" and off.enabled is False
    text = compliance.render_markdown(list(rows.values()))
    assert "| Open | yes | allow-all |" in text and "Public listings" in text


@pytest.mark.django_db
def test_the_command_records_a_review_and_lists_what_still_needs_one():
    _site("Alpha")
    _site("Beta")
    out = StringIO()
    call_command("compliance_register", review="Alpha", terms="Read 2026-10-15: no mention of bots.",
                 contact="web@alpha.test", stdout=out)
    text = out.getvalue()
    assert "Alpha: marked as reviewed." in text
    assert "1 enabled site(s) need a terms-of-use review." in text      # Beta
    comp = SiteCompliance.objects.get(site__name="Alpha")
    assert comp.takedown_contact == "web@alpha.test" and comp.last_reviewed_at is not None
    with pytest.raises(CommandError):
        call_command("compliance_register", review="Nope", stdout=StringIO())


@pytest.mark.django_db
def test_takedown_disables_the_site_and_purges_only_its_data():
    gone, kept = _site("Gone"), _site("Kept")
    shared = Property.objects.create()
    only_gone = Property.objects.create()
    a = _listing(gone, "1", prop=only_gone)
    b = _listing(gone, "2", block="calle ayacucho 900", prop=shared)
    c = _listing(kept, "3", prop=shared)
    Observation.objects.create(listing=a, native_price=100, native_currency="USD")
    Geocode.objects.create(query="x|calle ayacucho 900", status="ok", lat=1, lon=1)       # only Gone's listing used it
    from watcher.geo.geocode import query_for
    Geocode.objects.create(query=query_for(c)[0], status="ok", lat=2, lon=2)                # Kept's listing uses it

    removed = takedown(gone, "agency asked")
    assert removed["listings"] == 2 and removed["properties"] == 1
    assert not Listing.objects.filter(site=gone).exists() and not Observation.objects.exists()
    assert Listing.objects.filter(pk=c.pk).exists() and Property.objects.filter(pk=shared.pk).exists()
    assert not Property.objects.filter(pk=only_gone.pk).exists()
    assert Geocode.objects.count() == 1 and Geocode.objects.get().query == query_for(c)[0]
    gone.refresh_from_db()
    assert gone.enabled is False
    comp = SiteCompliance.objects.get(site=gone)
    assert comp.takedown_at is not None and comp.takedown_reason == "agency asked"
    assert b.pk  # (deleted rows keep their ids in memory; nothing else to assert)


@pytest.mark.django_db
def test_the_takedown_command_is_a_dry_run_unless_confirmed():
    site = _site("Target")
    _listing(site, "9")
    out = StringIO()
    call_command("takedown_site", "Target", stdout=out)
    assert "Would disable Target and delete 1 listing(s)" in out.getvalue()
    assert Listing.objects.count() == 1 and Site.objects.get(pk=site.pk).enabled
    out = StringIO()
    call_command("takedown_site", "Target", reason="owner request", yes=True, stdout=out)
    assert "removed 1 listing(s)" in out.getvalue()
    assert Listing.objects.count() == 0 and not Site.objects.get(pk=site.pk).enabled
    with pytest.raises(CommandError):
        call_command("takedown_site", "Missing", yes=True, stdout=StringIO())


@pytest.mark.django_db
def test_the_takedown_command_can_remove_the_cloud_copy_too(monkeypatch):
    calls = []

    class FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def delete(self, table, filters):
            calls.append((table, filters))

    monkeypatch.setattr("watcher.management.commands.takedown_site.CloudClient", FakeClient)
    site = _site("Cloudy")
    call_command("takedown_site", "Cloudy", yes=True, cloud=True, stdout=StringIO())
    assert calls == [("sites", {"id": f"eq.{site.pk}"})]


def test_the_user_agent_links_to_the_bot_page_only_when_configured(monkeypatch):
    import importlib

    import config.settings as settings_module
    monkeypatch.setenv("PW_BOT_URL", "https://pw.example/bot.html")
    assert "; +https://pw.example/bot.html)" in importlib.reload(settings_module).WATCHER["USER_AGENT"]
    monkeypatch.delenv("PW_BOT_URL")
    assert importlib.reload(settings_module).WATCHER["USER_AGENT"].endswith("@gmail.com)")
