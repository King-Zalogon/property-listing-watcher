"""Raw crawl snapshots and offline replay (Issue #223)."""
import gzip
import json
from io import StringIO

import httpx
import pytest
from django.core.management import call_command

from watcher.fetch import snapshots
from watcher.fetch.fetcher import CrawlBudgetExceeded, Fetcher
from watcher.models import Platform, Site
from watcher.services.ingest import build_adapter, ingest_site

from .conftest import BASE_URL, fixture

PAGE = (
    '<div class="card"><h2>Departamento 3 amb Monroe 5100</h2><span class="price">USD 84.000</span>'
    '<a href="mailto:ventas@agencia.com.ar">Escribinos</a> <a href="tel:+5491144556677">Llamar</a>'
    '<a class="wa" href="https://wa.me/5491144556677?text=hola">WhatsApp</a>'
    '<p>Consultas: ventas@agencia.com.ar - Tel: 11 4455-6677</p><p>Cel. +54 9 11 4455 6677</p>'
    f'<p>{"Excelente propiedad con amplios ambientes y mucha luz natural. " * 8}</p></div>')


def test_scrub_removes_contact_data_and_free_text_but_keeps_what_a_parser_reads():
    out = snapshots.scrub(PAGE, "text/html")
    assert "ventas@agencia.com.ar" not in out and "4455" not in out and "5491144556677" not in out
    assert 'href="#redacted"' in out and out.count("#redacted") == 3
    assert "Departamento 3 amb Monroe 5100" in out and "USD 84.000" in out and 'class="card"' in out
    assert 0 < out.count("Excelente propiedad") < 8                                   # the long block is cut
    assert max(len(t) for t in __import__("re").findall(r">([^<>]+)<", out)) <= snapshots.MAX_TEXT_RUN + 1


def test_scrub_json_ld_and_json_bodies():
    ld = {"@type": "Product", "name": "Depto Monroe", "offers": {"price": 84000}, "telephone": "+54 11 4455 6677",
          "description": "x" * 500, "email": "a@b.com"}
    html = f'<script type="application/ld+json">{json.dumps(ld)}</script><p>ok</p>'
    out = snapshots.scrub(html, "text/html")
    data = json.loads(out.split(">", 1)[1].split("</script>")[0])
    assert data["name"] == "Depto Monroe" and data["offers"]["price"] == 84000
    assert data["telephone"] == "" and data["email"] == "" and len(data["description"]) <= snapshots.MAX_TEXT_RUN + 1
    api = json.loads(snapshots.scrub(json.dumps({"results": [{"id": 7, "price": 1, "contact_phone": "1144",
                                                                "title": "Ver a juan@x.com"}]}), "application/json"))
    assert api["results"][0] == {"id": 7, "price": 1, "contact_phone": "", "title": "Ver a redacted@example.invalid"}


def test_scrub_leaves_a_non_json_script_alone_except_for_emails():
    out = snapshots.scrub("<script>var a = 1; var mail = 'x@y.com';</script>", "text/html")
    assert "var a = 1;" in out and "x@y.com" not in out


@pytest.fixture
def site(db):
    return Site.objects.create(name="Hakim", base_url=BASE_URL, platform=Platform.TOKKO)


def _page(i, body="<p>x</p>", method="GET", payload=""):
    return {"method": method, "url": f"https://s.test/{i}", "status": 200, "content_type": "text/html",
            "payload": payload, "body": body}


def test_save_keeps_two_kinds_per_site_replaces_the_previous_and_caps_size(site, tmp_path):
    assert snapshots.save(site, "good", [], root=tmp_path) is None
    snapshots.save(site, "good", [_page(1)], {"note": "first"}, root=tmp_path)
    snapshots.save(site, "failed", [_page(2)], root=tmp_path)
    snapshots.save(site, "good", [_page(3)], {"note": "second"}, root=tmp_path)             # replaces the first good
    assert [p["url"] for p in snapshots.load(site, "good", root=tmp_path).pages] == ["https://s.test/3"]
    assert snapshots.load(site, "good", root=tmp_path).meta["note"] == "second"
    assert snapshots.load(site, "failed", root=tmp_path).pages[0]["url"] == "https://s.test/2"
    assert sorted(p.name for p in (tmp_path / f"site-{site.pk}").iterdir()) == ["failed.json.gz", "good.json.gz"]
    with gzip.open(tmp_path / f"site-{site.pk}" / "good.json.gz", "rt", encoding="utf-8") as f:
        assert json.load(f)["site"] == "Hakim"
    snapshots.save(site, "good", [_page(i) for i in range(30)], root=tmp_path)
    assert len(snapshots.load(site, "good", root=tmp_path).pages) == snapshots.MAX_PAGES
    big = "x" * (snapshots.MAX_TOTAL_BYTES // 2 + 1)
    snapshots.save(site, "good", [_page(1, big), _page(2, big), _page(3, big)], root=tmp_path)
    assert len(snapshots.load(site, "good", root=tmp_path).pages) == 1                      # the total cap stops the rest
    assert snapshots.load(site, "failed", root=tmp_path.parent / "elsewhere") is None
    with pytest.raises(ValueError):
        snapshots.save(site, "other", [_page(1)], root=tmp_path)


def test_the_snapshot_client_answers_gets_and_posts_and_remembers_what_it_lacked():
    pages = [_page(1, "one"), _page("api", '{"ok": 1}', method="POST", payload=snapshots.payload_key({"q": 1}))]
    client = snapshots.SnapshotClient(pages)
    assert client.get("https://s.test/1").text == "one" and client.get("https://s.test/1#frag").status_code == 200
    assert client.post_json("https://s.test/api", {"q": 1}).json() == {"ok": 1}
    assert client.get("https://s.test/nope").status_code == 404
    assert client.post_json("https://s.test/api", {"q": 2}).status_code == 404
    assert client.missing == ["https://s.test/nope", "POST https://s.test/api"]


def test_the_fetcher_keeps_the_scrubbed_answers_of_a_crawl_but_not_robots_and_not_past_the_cap():
    def respond(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\n")
        return httpx.Response(200, text=PAGE, headers={"content-type": "text/html"})

    fetcher = Fetcher("t", delay_seconds=0, transport=httpx.MockTransport(respond))
    site = type("S", (), {"name": "X"})()
    with fetcher.crawl_context(site, 60) as telemetry:
        fetcher.get("https://example.test/robots.txt")
        for i in range(snapshots.MAX_PAGES + 5):
            fetcher.get(f"https://example.test/p{i}")
    assert len(telemetry.pages) == snapshots.MAX_PAGES
    assert all("ventas@agencia" not in p["body"] and p["method"] == "GET" and p["status"] == 200 for p in telemetry.pages)
    fetcher.close()


def _fetcher(routes):
    def respond(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404, text="")
        key = request.url.path + (f"?{request.url.query.decode()}" if request.url.query else "")
        return httpx.Response(200, text=routes[key], headers={"content-type": "text/html"})
    return Fetcher("t", delay_seconds=0, max_retries=1, transport=httpx.MockTransport(respond))


GOOD = {"/Venta": "venta_page1.html", "/Venta?p=2": "venta_p2.html", "/Venta?p=3": "venta_end.html"}


@pytest.fixture
def snap_root(tmp_path, settings):
    settings.WATCHER = {**settings.WATCHER, "SNAPSHOT_DIR": str(tmp_path)}
    return tmp_path


def test_a_good_run_keeps_a_good_snapshot_and_a_failed_one_keeps_a_failed_snapshot_that_replays_the_failure(
        site, snap_root):
    fetcher = _fetcher({k: fixture(v) for k, v in GOOD.items()})
    report = ingest_site(site, fx=None, fetcher=fetcher)
    fetcher.close()
    assert report.complete and snapshots.load(site, "good") is not None and snapshots.load(site, "failed") is None
    assert len(snapshots.load(site, "good").pages) == 3

    fetcher = _fetcher({"/Venta": fixture("venta_broken.html")})
    report = ingest_site(site, fx=None, fetcher=fetcher)                   # the site's page changed shape
    fetcher.close()
    assert report.anomaly
    failed = snapshots.load(site, "failed")
    assert failed is not None and "venta_broken" not in failed.pages[0]["url"]
    assert snapshots.load(site, "good").pages[0]["body"] != failed.pages[0]["body"]       # the good one is untouched

    # The acceptance criterion: the failure reproduces offline, from the stored bytes alone.
    client = snapshots.SnapshotClient.from_snapshot(failed)
    replay = build_adapter(site, client).crawl()
    assert replay.anomaly and not replay.listings
    again = build_adapter(site, snapshots.SnapshotClient.from_snapshot(snapshots.load(site, "good"))).crawl()
    assert len(again.listings) == 40 and not again.anomaly


def test_replay_snapshot_reports_the_outcome_and_can_turn_the_pages_into_fixtures(site, snap_root, monkeypatch, tmp_path):
    fetcher = _fetcher({k: fixture(v) for k, v in GOOD.items()})
    ingest_site(site, fx=None, fetcher=fetcher)
    fetcher.close()
    out = StringIO()
    call_command("replay_snapshot", "Hakim", kind="good", stdout=out)
    assert "good snapshot of 3 page(s)" in out.getvalue() and "replay: 40 listing(s), complete=True, anomaly=False" in out.getvalue()
    fixtures = tmp_path / "fx"
    monkeypatch.setattr("watcher.management.commands.replay_snapshot.FIXTURES", fixtures)
    call_command("replay_snapshot", "Hakim", kind="good", to_fixtures="hakim_good", stdout=out)
    assert (fixtures / "hakim_good.manifest.json").exists() and (fixtures / "hakim_good_p1.html").exists()
    offline = snapshots.client_from_manifest(fixtures / "hakim_good.manifest.json")
    assert len(build_adapter(site, offline).crawl().listings) == 40
    with pytest.raises(Exception, match="no failed snapshot"):
        call_command("replay_snapshot", "Hakim", kind="failed", stdout=StringIO())
    with pytest.raises(Exception, match="No site"):
        call_command("replay_snapshot", "Nope", stdout=StringIO())


def test_snapshots_can_be_turned_off(site, snap_root, settings):
    settings.WATCHER = {**settings.WATCHER, "SNAPSHOTS": False}
    fetcher = _fetcher({k: fixture(v) for k, v in GOOD.items()})
    ingest_site(site, fx=None, fetcher=fetcher)
    fetcher.close()
    assert snapshots.load(site, "good") is None


@pytest.mark.parametrize("enabled", [True, False])
def test_timeout_preserves_only_bounded_diagnostics(site, snap_root, settings, monkeypatch, enabled):
    settings.WATCHER = {**settings.WATCHER, "SNAPSHOTS": enabled}
    snapshots.save(site, "good", [_page(1)])
    before = snapshots.load(site, "good")
    with _fetcher({"/Venta": fixture("venta_page1.html") + PAGE}) as fetcher:
        def check_budget():
            if fetcher._crawl_telemetry.pages:
                raise CrawlBudgetExceeded("site crawl exceeded its budget")

        monkeypatch.setattr(fetcher, "_before_request", check_budget)
        report = ingest_site(site, fx=None, fetcher=fetcher)

    assert report.timed_out and not report.complete and not report.anomaly
    assert not site.listings.exists()
    assert snapshots.load(site, "good") == before
    failed = snapshots.load(site, "failed")
    if enabled:
        assert failed.meta["complete"] is False
        assert "timed out" in failed.meta["note"]
        assert len(failed.pages) == 1
        assert "ventas@agencia.com.ar" not in failed.pages[0]["body"]
    else:
        assert failed is None
