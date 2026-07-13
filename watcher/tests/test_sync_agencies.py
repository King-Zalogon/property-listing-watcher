"""sync_agencies: URL normalization, diff, dry-run-by-default, gates, push-new.

All network + GitHub interactions are mocked — no live calls in the suite.
"""
import pytest
from django.core.management import call_command

from watcher.models import Platform, Site, SiteHealth
from watcher.services import agency_list

MODULE = "watcher.management.commands.sync_agencies"


# --- normalization / rendering (service) ------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("http://www.Hakimprop.com.ar/", "https://hakimprop.com.ar"),
    ("hakimprop.com.ar", "https://hakimprop.com.ar"),
    ("https://mandiapropiedades.com", "https://mandiapropiedades.com"),
    ("https://www.cifre.com.ar/?q=1#x", "https://cifre.com.ar"),
    ("", ""),
])
def test_normalize_url(raw, expected):
    assert agency_list.normalize_url(raw) == expected


def test_render_agencies_txt_sorts_dedups_normalizes():
    body = agency_list.render_agencies_txt(
        ["https://www.b.com/", "https://a.com", "http://a.com", "https://c.com"]
    )
    assert body == "https://a.com\nhttps://b.com\nhttps://c.com\n"


# --- fixtures ---------------------------------------------------------------

@pytest.fixture
def seeded(db):
    a = Site.objects.create(name="A", base_url="https://www.knowna.com.ar",
                            platform=Platform.TOKKO, enabled=True)
    Site.objects.create(name="B", base_url="https://knownb.com",
                        platform=Platform.PIXEL, enabled=False)  # disabled still counts
    c = Site.objects.create(name="C", base_url="https://knownc.com.ar",
                            platform=Platform.TOKKO, enabled=True)
    SiteHealth.objects.create(site=c, paused=True)  # paused still counts
    return a


def _patch_fetch(monkeypatch, urls):
    monkeypatch.setattr(f"{MODULE}.fetch_public_list", lambda *a, **k: set(urls))


# --- forward: diff + dry-run -------------------------------------------------

def test_diff_skips_known_regardless_of_status_dry_runs_only_new(seeded, monkeypatch):
    _patch_fetch(monkeypatch, {
        "https://knowna.com.ar",   # matches www-form in DB after normalization
        "https://knownb.com",      # disabled site — still known
        "https://knownc.com.ar",   # paused site — still known
        "https://new1.com.ar",
        "https://new2.com.ar",
    })
    calls = []
    monkeypatch.setattr(f"{MODULE}.call_command",
                        lambda name, *a, **k: calls.append((name, a)))

    call_command("sync_agencies", "--list-url", "http://x/agencies.txt", "--delay", "0")

    invoked = sorted(a[0] for (name, a) in calls if name == "add_site")
    assert invoked == ["https://new1.com.ar", "https://new2.com.ar"]
    # dry-run: no --auto-approve passed to add_site
    assert all("--auto-approve" not in a for (name, a) in calls)


def test_dry_run_writes_nothing(seeded, monkeypatch):
    _patch_fetch(monkeypatch, {"https://new1.com.ar"})
    monkeypatch.setattr(f"{MODULE}.call_command", lambda *a, **k: None)
    before = Site.objects.count()
    call_command("sync_agencies", "--list-url", "http://x", "--delay", "0")
    assert Site.objects.count() == before


def test_no_new_candidates_reports_nothing(seeded, monkeypatch):
    _patch_fetch(monkeypatch, {"https://knowna.com.ar", "https://knownb.com", "https://knownc.com.ar"})
    called = []
    monkeypatch.setattr(f"{MODULE}.call_command", lambda *a, **k: called.append(a))
    call_command("sync_agencies", "--list-url", "http://x", "--delay", "0")
    assert called == []  # add_site never invoked


def test_network_failure_on_one_candidate_does_not_abort_the_batch(seeded, monkeypatch):
    # A DNS failure / connection error surfaces from call_command as a raw
    # exception, not a CommandError -- confirm the loop catches it and still
    # reaches the remaining candidates instead of crashing the whole run.
    _patch_fetch(monkeypatch, {"https://broken.com.ar", "https://new2.com.ar"})
    calls = []

    def fake_call_command(name, *a, **k):
        calls.append((name, a))
        if a and a[0] == "https://broken.com.ar":
            raise ConnectionError("[Errno 11001] getaddrinfo failed")

    monkeypatch.setattr(f"{MODULE}.call_command", fake_call_command)
    call_command("sync_agencies", "--list-url", "http://x", "--delay", "0")

    invoked = sorted(a[0] for (name, a) in calls if name == "add_site")
    assert invoked == ["https://broken.com.ar", "https://new2.com.ar"]


def test_auto_approve_passes_flag_to_add_site(seeded, monkeypatch):
    _patch_fetch(monkeypatch, {"https://new1.com.ar"})
    calls = []
    monkeypatch.setattr(f"{MODULE}.call_command",
                        lambda name, *a, **k: calls.append((name, a)))
    call_command("sync_agencies", "--auto-approve", "--list-url", "http://x", "--delay", "0")
    addsite = [a for (name, a) in calls if name == "add_site"]
    assert addsite and all("--auto-approve" in a for a in addsite)


# --- reverse: push-new -------------------------------------------------------

def test_push_new_opens_pr_for_db_only_urls(seeded, monkeypatch):
    # public list is missing knownb -> it's DB-only and should be proposed.
    _patch_fetch(monkeypatch, {"https://knowna.com.ar", "https://knownc.com.ar"})
    captured = {}
    monkeypatch.setattr(f"{MODULE}.open_public_list_pr",
                        lambda urls, **k: captured.setdefault("urls", list(urls)) or "https://pr/9")
    call_command("sync_agencies", "--push-new", "--list-url", "http://x")
    assert captured["urls"] == ["https://knownb.com"]


def test_push_new_nothing_when_consistent(seeded, monkeypatch):
    _patch_fetch(monkeypatch, {"https://knowna.com.ar", "https://knownb.com", "https://knownc.com.ar"})
    called = []
    monkeypatch.setattr(f"{MODULE}.open_public_list_pr",
                        lambda *a, **k: called.append(a) or "https://pr/x")
    call_command("sync_agencies", "--push-new", "--list-url", "http://x")
    assert called == []  # no PR attempted when repos are consistent
