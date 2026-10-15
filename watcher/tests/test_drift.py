"""Structural drift detection (Issue #250): page shape, the per-site baseline and the early-warning alert."""
import json
import re
from pathlib import Path

import httpx
import pytest

from watcher.fetch.fetcher import Fetcher
from watcher.fetch.shape import MAX_TOKENS, page_shape, similarity
from watcher.models import Notification, Site, SiteDrift
from watcher.services import drift
from watcher.services.health_alerts import run_operational_alerts

FIXTURES = Path(__file__).parent / "fixtures"
CATALOGS = ["tokko_theme_b.html", "mandia_sale_p1.html", "ashardjian_ventacasa.html", "elite_venta.html",
            "oppel_venta.html", "guimat_venta.html", "quercia_venta.html"]


def _html(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


def _shape(name):
    return page_shape(_html(name), "text/html")


def _rename_classes(html):
    """A redesign in miniature: every CSS class gets a new name."""
    return re.sub(r'class="([^"]*)"', lambda m: 'class="' + " ".join(c + "-v2" for c in m.group(1).split()) + '"', html)


def test_two_pages_of_one_site_have_the_same_shape_and_other_sites_do_not():
    assert similarity(_shape("mandia_sale_p1.html"), _shape("mandia_sale_p2.html")) > 0.95
    assert similarity(_shape("ashardjian_ventacasa.html"), _shape("ashardjian_ventadeptos.html")) > 0.95
    assert similarity(_shape("elite_venta.html"), _shape("oppel_venta.html")) < 0.3


@pytest.mark.parametrize("name", CATALOGS)
def test_a_simulated_redesign_is_far_from_the_original(name):
    original = _shape(name)
    assert similarity(original, page_shape(_rename_classes(_html(name)), "text/html")) < 0.3


@pytest.mark.parametrize("name", CATALOGS)
def test_a_page_with_more_or_fewer_listings_keeps_its_shape(name):
    other_text = re.sub(r">([^<]+)<", lambda m: ">" + m.group(1).replace("0", "1") + "<", _html(name))   # prices, titles
    assert similarity(_shape(name), page_shape(other_text, "text/html")) > 0.95


def test_generated_class_names_are_ignored():
    a = page_shape('<body><div class="card css-1x2y3z"><p class="price sc-bdVaJa">1</p></div></body>')
    b = page_shape('<body><div class="card css-9q8w7e"><p class="price sc-xYzAbC">2</p></div></body>')
    assert a == b


def test_json_shape_uses_key_paths_and_collapses_list_positions():
    one = {"results": [{"id": 1, "price": {"amount": 10, "currency": "USD"}}]}
    many = {"results": [{"id": i, "price": {"amount": i, "currency": "USD"}} for i in range(30)]}
    renamed = {"results": [{"id": 1, "cost": {"value": 10, "unit": "USD"}}]}
    a, b, c = (page_shape(json.dumps(x), "application/json") for x in (one, many, renamed))
    assert a == b and "results[].price.amount" in a
    assert similarity(a, c) < 0.5


def test_unreadable_bodies_have_no_shape_and_shapes_are_bounded():
    assert page_shape("") is None and page_shape("plain words", "text/plain") is None
    assert page_shape("{not json", "application/json") is None
    big = "<body>" + "".join(f'<div class="c{chr(97 + i % 26)}{chr(97 + i // 26)}x">x</div>' for i in range(1000)) + "</body>"
    assert len(page_shape(big)) <= MAX_TOKENS
    assert similarity([], []) == 1.0 and similarity(["a"], []) == 0.0


class _Site:
    name = "Example"


def test_the_fetcher_keeps_the_shape_of_the_first_catalog_page_but_not_robots(monkeypatch):
    def respond(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow:\n")
        return httpx.Response(200, text=_html("mandia_sale_p1.html") if request.url.path == "/a"
                              else _html("elite_venta.html"), headers={"content-type": "text/html"})

    fetcher = Fetcher("t", delay_seconds=0, transport=httpx.MockTransport(respond))
    with fetcher.crawl_context(_Site(), 60) as telemetry:
        fetcher.get("https://example.test/robots.txt")
        assert telemetry.entry_shape is None
        fetcher.get("https://example.test/a")
        fetcher.get("https://example.test/b")
    assert telemetry.entry_shape == _shape("mandia_sale_p1.html")            # the first catalog page only
    fetcher.close()


@pytest.mark.django_db
def test_the_first_run_sets_the_baseline_and_a_redesign_is_flagged_in_one_run():
    site = Site.objects.create(name="A", base_url="https://a.test")
    original = _shape("mandia_sale_p1.html")
    row = drift.observe(site, original, clean=True)
    assert row.baseline_shape == original and not row.flagged
    row = drift.observe(site, _shape("mandia_sale_p2.html"), clean=True)             # another page, same design
    assert not row.flagged and row.similarity > 0.95
    row = drift.observe(site, page_shape(_rename_classes(_html("mandia_sale_p1.html"))), clean=True)
    assert row.flagged and row.similarity < 0.3 and "redesign" in row.reason
    assert similarity(row.baseline_shape, original) > 0.95                          # the old baseline is kept


@pytest.mark.django_db
def test_a_redesign_the_parser_survives_is_adopted_after_three_clean_runs():
    site = Site.objects.create(name="B", base_url="https://b.test")
    drift.observe(site, _shape("elite_venta.html"), clean=True)
    new = _shape("oppel_venta.html")
    for run in (1, 2):
        row = drift.observe(site, new, clean=True)
        assert row.flagged and row.candidate_runs == run
    row = drift.observe(site, new, clean=True)
    assert not row.flagged and row.baseline_shape == new and row.similarity == 1.0


@pytest.mark.django_db
def test_a_failed_run_never_counts_toward_adopting_the_new_structure():
    site = Site.objects.create(name="C", base_url="https://c.test")
    drift.observe(site, _shape("elite_venta.html"), clean=True)
    new = _shape("oppel_venta.html")
    drift.observe(site, new, clean=True)
    drift.observe(site, new, clean=True)
    row = drift.observe(site, new, clean=False)
    assert row.flagged and row.candidate_runs == 0
    for _ in range(2):
        assert drift.observe(site, new, clean=True).flagged
    assert not drift.observe(site, new, clean=True).flagged


@pytest.mark.django_db
def test_the_structure_coming_back_clears_the_flag_and_no_shape_means_no_verdict():
    site = Site.objects.create(name="D", base_url="https://d.test")
    original = _shape("elite_venta.html")
    drift.observe(site, original, clean=True)
    assert drift.observe(site, _shape("oppel_venta.html"), clean=True).flagged
    row = drift.observe(site, original, clean=True)
    assert not row.flagged and row.reason == "" and row.candidate_runs == 0
    assert drift.observe(site, None, clean=True) is None and drift.observe(site, [], clean=True) is None


@pytest.mark.django_db
def test_a_flagged_site_raises_one_health_alert_and_one_recovery():
    class Notifier:
        def __init__(self):
            self.sent = []

        def send(self, subject, items):
            self.sent.extend(items)

    site = Site.objects.create(name="E", base_url="https://e.test", enabled=True)
    SiteDrift.objects.create(site=site, baseline_shape=["a"], flagged=True, reason="structure is 5% like its usual one")
    notifier = Notifier()
    assert run_operational_alerts([], None, notifier) >= 1
    assert [i.title for i in notifier.sent if i.kind == "drift"] == ["STRUCTURE CHANGED: E"]
    assert Notification.objects.filter(kind="drift", key=str(site.pk)).exists()
    again = Notifier()
    run_operational_alerts([], None, again)
    assert not [i for i in again.sent if i.kind == "drift"]                          # not repeated
    SiteDrift.objects.filter(site=site).update(flagged=False, reason="")
    last = Notifier()
    run_operational_alerts([], None, last)
    assert [i.title for i in last.sent if i.kind == "drift"] == ["RECOVERED: E page structure is back to normal"]


@pytest.mark.django_db
def test_ingest_records_the_baseline_and_flags_a_redesigned_catalog_even_when_parsing_breaks():
    from watcher.models import Platform
    from watcher.services.ingest import ingest_site

    from .conftest import BASE_URL, fixture

    def served(page1):
        pages = {"/Venta": page1, "/Venta?p=2": fixture("venta_p2.html"), "/Venta?p=3": fixture("venta_end.html")}

        def respond(request):
            if request.url.path == "/robots.txt":
                return httpx.Response(404, text="")
            key = request.url.path + (f"?{request.url.query.decode()}" if request.url.query else "")
            return httpx.Response(200, text=pages[key], headers={"content-type": "text/html"})
        return Fetcher("t", delay_seconds=0, max_retries=1, transport=httpx.MockTransport(respond))

    site = Site.objects.create(name="Hakim", base_url=BASE_URL, platform=Platform.TOKKO)
    fetcher = served(fixture("venta_page1.html"))
    report = ingest_site(site, fx=None, fetcher=fetcher)
    fetcher.close()
    assert not report.anomaly and site.drift.baseline_shape and not site.drift.flagged

    fetcher = served(_rename_classes(fixture("venta_page1.html")))
    report = ingest_site(site, fx=None, fetcher=fetcher)
    fetcher.close()
    site.drift.refresh_from_db()
    assert site.drift.flagged and site.drift.similarity < 0.3
