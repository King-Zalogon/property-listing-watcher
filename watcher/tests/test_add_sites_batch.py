"""Integration tests for `manage.py add_sites_batch` -- fully offline (a fake
fetcher stands in for the network), covering the per-site status outcomes:
added/dry-run-ok, needs-review, rejected (robots), and skipped (dupe)."""
from io import StringIO

import pytest
import yaml
from django.core.management import call_command

from watcher.models import Platform, Site, SiteConfig

from .conftest import fixture

TOKKO_BASE = "https://hakim.example.com"
ELITE_BASE = "https://elitepropiedades.com.ar"
UNKNOWN_BASE = "https://mystery-agency.example.com"


class FakeResponse:
    def __init__(self, text="", status_code=200):
        self.text = text
        self.status_code = status_code


class FakeFetcher:
    """Stands in for watcher.fetch.fetcher.Fetcher: a URL -> (body, status) map."""

    def __init__(self, routes):
        self.routes = routes
        self.user_agent = "PropertyWatcher/test"

    def get(self, url, headers=None, check_robots=True, redirect_guard=None):
        body, status = self.routes.get(url, ("", 404))
        return FakeResponse(body, status)

    def close(self):
        pass


def _write_config(tmp_path, entries):
    path = tmp_path / "batch.yaml"
    path.write_text(yaml.safe_dump(entries), encoding="utf-8")
    return str(path)


def _run(monkeypatch, routes, entries, tmp_path, auto_approve=False):
    monkeypatch.setattr(
        "watcher.management.commands.add_sites_batch.build_fetcher",
        lambda: FakeFetcher(routes),
    )
    out = StringIO()
    config_path = _write_config(tmp_path, entries)
    kwargs = {"config": config_path, "stdout": out}
    if auto_approve:
        kwargs["auto_approve"] = True
    call_command("add_sites_batch", **kwargs)
    return out.getvalue()


@pytest.mark.django_db
def test_tokko_candidate_added_with_no_siteconfig(monkeypatch, tmp_path):
    routes = {
        TOKKO_BASE + "/robots.txt": ("", 404),
        TOKKO_BASE: (fixture("venta_page1.html"), 200),
        TOKKO_BASE + "/Venta": (fixture("venta_page1.html"), 200),
        TOKKO_BASE + "/Venta?p=2": (fixture("venta_end.html"), 200),
    }
    entries = [{"name": "Hakim", "url": TOKKO_BASE, "platform_hint": "tokko"}]
    out = _run(monkeypatch, routes, entries, tmp_path, auto_approve=True)
    assert "[       added]" in out

    site = Site.objects.get(base_url=TOKKO_BASE)
    assert site.platform == Platform.TOKKO
    assert site.enabled is True            # passed the quality gates (Issue #108)
    assert site.health.probation_runs_left == 0   # a dedicated adapter needs no probation
    assert "; enabled" in out and "probation" not in out   # and the report does not claim one (#123)
    assert not SiteConfig.objects.filter(site=site).exists()


@pytest.mark.django_db
def test_realhomes_candidate_added_with_preset_siteconfig(monkeypatch, tmp_path):
    routes = {
        ELITE_BASE + "/robots.txt": ("", 404),
        ELITE_BASE: (fixture("elite_venta.html"), 200),
        ELITE_BASE + "/venta/": (fixture("elite_venta.html"), 200),
    }
    entries = [{"name": "Elite", "url": ELITE_BASE, "platform_hint": "realhomes"}]
    out = _run(monkeypatch, routes, entries, tmp_path, auto_approve=True)
    assert "[       added]" in out

    site = Site.objects.get(base_url=ELITE_BASE)
    config = SiteConfig.objects.get(site=site)
    assert config.selector_origin == SiteConfig.Origin.PRESET
    assert config.source_type == SiteConfig.SourceType.SELECTORS


@pytest.mark.django_db
def test_dry_run_without_auto_approve_persists_nothing(monkeypatch, tmp_path):
    routes = {
        TOKKO_BASE + "/robots.txt": ("", 404),
        TOKKO_BASE: (fixture("venta_page1.html"), 200),
        TOKKO_BASE + "/Venta": (fixture("venta_page1.html"), 200),
        TOKKO_BASE + "/Venta?p=2": (fixture("venta_end.html"), 200),
    }
    entries = [{"name": "Hakim", "url": TOKKO_BASE, "platform_hint": "tokko"}]
    out = _run(monkeypatch, routes, entries, tmp_path, auto_approve=False)
    assert "[  dry-run-ok]" in out
    assert not Site.objects.filter(base_url=TOKKO_BASE).exists()


@pytest.mark.django_db
def test_robots_disallow_rejects_without_override(monkeypatch, tmp_path):
    routes = {
        TOKKO_BASE + "/robots.txt": ("User-agent: *\nDisallow: /\n", 200),
        TOKKO_BASE: (fixture("venta_page1.html"), 200),
    }
    entries = [{"name": "Hakim", "url": TOKKO_BASE, "platform_hint": "tokko"}]
    out = _run(monkeypatch, routes, entries, tmp_path, auto_approve=True)
    assert "[    rejected]" in out
    assert "robots.txt" in out
    assert not Site.objects.filter(base_url=TOKKO_BASE).exists()


@pytest.mark.django_db
def test_unknown_platform_with_no_spec_needs_review(monkeypatch, tmp_path):
    routes = {
        UNKNOWN_BASE + "/robots.txt": ("", 404),
        UNKNOWN_BASE: ("<html><body>Nothing recognizable here, no cards.</body></html>", 200),
    }
    entries = [{"name": "Mystery", "url": UNKNOWN_BASE, "platform_hint": ""}]
    out = _run(monkeypatch, routes, entries, tmp_path, auto_approve=True)
    assert "[needs-review]" in out
    assert "rung 3" in out
    assert not Site.objects.filter(base_url=UNKNOWN_BASE).exists()


@pytest.mark.django_db
def test_existing_site_is_skipped(monkeypatch, tmp_path):
    Site.objects.create(name="Hakim", base_url=TOKKO_BASE, platform=Platform.TOKKO)
    entries = [{"name": "Hakim", "url": TOKKO_BASE, "platform_hint": "tokko"}]
    out = _run(monkeypatch, {}, entries, tmp_path, auto_approve=True)
    assert "[     skipped]" in out
    assert Site.objects.filter(base_url=TOKKO_BASE).count() == 1


@pytest.mark.django_db
def test_manual_spec_overrides_tokko_fingerprint_false_positive(monkeypatch, tmp_path):
    # Guimat's photos are hosted on the Tokkobroker CDN, which false-positives
    # detect_platform as TOKKO even though it's a fully custom site with its
    # own hand-authored spec in site_specs.py -- the spec must win, and the
    # persisted Site must be OTHER so future scheduled crawls don't silently
    # revert to the wrong dedicated Tokko adapter.
    guimat_base = "https://guimatpropiedades.com.ar"
    routes = {
        guimat_base + "/robots.txt": ("", 404),
        guimat_base: ('<html><body><img src="https://static.tokkobroker.com/x.jpg"></body></html>', 200),
        guimat_base + "/venta?flo%5B%5D=24753": (fixture("guimat_venta.html"), 200),
    }
    entries = [{"name": "Guimat", "url": guimat_base, "platform_hint": "custom"}]
    # The saved fixture is a trimmed two-card page; real config-driven sites need 3 listings.
    monkeypatch.setattr("watcher.services.site_quality.MIN_LISTINGS", 2)
    out = _run(monkeypatch, routes, entries, tmp_path, auto_approve=True)
    assert "[       added]" in out

    site = Site.objects.get(base_url=guimat_base)
    assert site.platform == Platform.OTHER  # not left as the tokko false-positive
    assert site.enabled is True and site.health.probation_runs_left == 3  # config-driven: on probation
    assert "enabled on probation (3 runs)" in out
    config = SiteConfig.objects.get(site=site)
    assert config.selector_origin == SiteConfig.Origin.MANUAL


@pytest.mark.django_db
def test_known_engine_limitation_flagged_not_generic_ladder_hint(monkeypatch, tmp_path):
    som_base = "https://ccacciapropiedades.com.ar"
    routes = {
        som_base + "/robots.txt": ("", 404),
        som_base: ("<html><body>no recognizable markers</body></html>", 200),
    }
    entries = [{"name": "Caccia", "url": som_base, "platform_hint": "som_network"}]
    out = _run(monkeypatch, routes, entries, tmp_path, auto_approve=True)
    assert "[needs-review]" in out
    assert "__doPostBack" in out


@pytest.mark.django_db
def test_site_config_is_used_for_the_dry_run_and_saved(monkeypatch, tmp_path):
    # Civile (Issue #71): a Tokko site whose catalog is /comprar, not /Venta.
    import re
    base = "https://civilepropiedades.com.ar"
    page1 = fixture("tokko_civile_comprar.html")
    last = re.sub(r'<a [^>]*rel="next"[^>]*>.*?</a>', "", page1, flags=re.S)
    routes = {
        base + "/robots.txt": ("", 404),
        base: (page1, 200),
        base + "/comprar": (page1, 200),
        base + "/comprar?page=2": (last, 200),
    }
    entries = [{"name": "Civile", "url": base, "platform_hint": "tokko",
                "site_config": {"tokko_category_path": "/comprar"}}]
    out = _run(monkeypatch, routes, entries, tmp_path, auto_approve=True)
    assert "12 listings parsed, 2 page(s), complete=True" in out
    site = Site.objects.get(base_url=base)
    assert site.platform == Platform.TOKKO and site.enabled is True
    assert site.site_config["tokko_category_path"] == "/comprar"


@pytest.mark.django_db  # the command now checks pending migrations before reading its config
def test_site_config_must_be_a_mapping(monkeypatch, tmp_path):
    from django.core.management.base import CommandError
    with pytest.raises(CommandError, match="site_config"):
        _run(monkeypatch, {}, [{"url": "https://x.example", "site_config": "/comprar"}], tmp_path)


@pytest.mark.django_db
def test_batch_prints_live_progress_and_a_final_report(monkeypatch, tmp_path):
    routes = {
        TOKKO_BASE + "/robots.txt": ("", 404),
        UNKNOWN_BASE + "/robots.txt": ("", 404),
        UNKNOWN_BASE: ("<html><body>Nothing recognizable here.</body></html>", 200),
    }
    entries = [{"name": "Mystery", "url": UNKNOWN_BASE, "platform_hint": ""}]
    out = _run(monkeypatch, routes, entries, tmp_path)
    assert "[1/1] Mystery ..." in out and "    -> needs-review" in out
    assert out.index("[1/1]") < out.index("1 candidate(s)")


@pytest.mark.django_db
def test_batch_ctrl_c_still_reports_the_sites_done_so_far(monkeypatch, tmp_path):
    from watcher.management.commands import add_sites_batch as mod

    calls = []

    def fake_process(self, cand, fetcher, auto_approve):
        calls.append(cand["name"])
        if len(calls) == 2:
            raise KeyboardInterrupt
        return {"name": cand["name"], "url": cand["url"], "status": "dry-run-ok", "platform": "", "reason": "",
                "network_note": ""}

    monkeypatch.setattr(mod.Command, "_process_one", fake_process)
    out = _run(monkeypatch, {}, [{"name": n, "url": f"https://{n}.example"} for n in ("a", "b", "c")], tmp_path)
    assert calls == ["a", "b"]                         # "c" never started
    assert "Interrupted after 1 of 3" in out and "1 candidate(s): dry-run-ok=1" in out
