"""Issue #93: the read-only JSON search API mode (POST /api/properties) used by the Argenprop/Adinco sites
(antar, bercovich, danielcohen), with the politeness rules of a normal crawl."""
import copy
import json
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from watcher.fetch.fetcher import Fetcher, RobotsDisallowed, SiteClient
from watcher.platforms.generic import GenericConfigAdapter, _fill_template, _set_path
from watcher.platforms.site_specs import spec_for_host
from watcher.services import site_quality

from .conftest import FakeResponse, fixture

HOSTS = {"antar": ("antarpropiedades.com.ar", "https://www.antarpropiedades.com.ar", 12435),
         "bercovich": ("bercovichprop.com.ar", "https://www.bercovichprop.com.ar", 7916),
         "cohen": ("danielcohenprop.com.ar", "https://www.danielcohenprop.com.ar", 7442)}


class FakeApi:
    """Stand-in for SiteClient.post_json: serves a list of response bodies by page, records the requests."""

    def __init__(self, pages, status=200):
        self.pages, self.status, self.calls = pages, status, []

    def post_json(self, url, payload):
        self.calls.append((url, copy.deepcopy(payload)))
        page = payload["options"]["page"]
        body = self.pages.get(page)
        if body is None:
            return FakeResponse("", status_code=404)
        text = body if isinstance(body, str) else json.dumps(body)
        return FakeResponse(text, status_code=self.status)


def _adapter(key, client=None):
    host, base, _ = HOSTS[key]
    return GenericConfigAdapter(SimpleNamespace(base_url=base, platform="other"), client, spec=spec_for_host(host))


def _page1(key):
    return json.loads(fixture(f"adinco_{key}_p1.json"))


def _shifted(page, offset, current, total=None, last=None):
    """A copy of a real page with other ids and codes, standing in for page 2, 3..."""
    out = copy.deepcopy(page)
    for item in out["data"]:
        item["id"] += offset
        item["code"] += offset
    out["meta"]["current_page"] = current
    if total is not None:
        out["meta"]["total"] = total
    if last is not None:
        out["meta"]["last_page"] = last
    return out


# --- the three agencies ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", HOSTS)
def test_spec_is_registered_read_only_and_targets_that_agency(key):
    host, _, real_estate_id = HOSTS[key]
    spec = spec_for_host(host)
    assert spec["api"]["read_only"] is True and spec["api"]["method"] == "POST"
    assert spec["api"]["body"]["realEstateId"] == real_estate_id
    assert spec["api"]["body"]["options"]["conditions"]["operationId"] == 1       # sales only
    assert spec_for_host("www." + host) is not None


@pytest.mark.parametrize("key", HOSTS)
def test_the_real_first_page_parses_into_clean_listings(key):
    _, base, _ = HOSTS[key]
    page = _page1(key)
    cards = [_adapter(key)._build(item, spec_for_host(HOSTS[key][0])["fields"]) for item in page["data"]]
    assert len(cards) == 10 and all(c is not None and c.has_core_fields() for c in cards)
    assert len({c.publication_id for c in cards}) == 10
    first, item = cards[0], page["data"][0]
    assert first.publication_id == str(item["id"])
    assert first.canonical_url == f"{base}/{item['realEstate']['slug']}-{item['code']}"
    assert first.operation_type == "sale" and first.native_currency == "USD"
    assert first.native_price == Decimal(str(item["price"]))
    assert first.address_block == f"{item['address']['street']} {item['address']['number']}"
    assert not first.neighborhood                               # the data has none: street + number only
    quality = site_quality.assess(cards, base)
    assert quality.ok, quality.failures                         # these sites pass the objective gates


def test_antar_first_listing_field_by_field():
    card = _adapter("antar")._build(_page1("antar")["data"][0], spec_for_host("antarpropiedades.com.ar")["fields"])
    assert card.property_type == "Departamento"
    assert card.native_price == Decimal("245000")
    assert card.covered_m2 == Decimal("95") and card.surface_kind == "covered"
    assert card.rooms is None                                   # "rooms": 0 means not filled in
    assert card.canonical_url.endswith("/antar-202")


def test_property_type_drops_the_cms_prefix():
    fields = spec_for_host("antarpropiedades.com.ar")["fields"]
    ph = next(i for i in _page1("antar")["data"] if i["type"] == "Tipo Casa PH")
    assert _adapter("antar")._build(ph, fields).property_type == "Casa PH"


# --- the crawl: pagination, completeness, failure ------------------------------------------------------

def test_crawl_walks_the_pages_and_is_complete_when_the_totals_match():
    p1 = _page1("antar")
    p1["meta"].update(last_page=2, total=17)
    p2 = _shifted(p1, 1000, 2)
    p2["data"] = p2["data"][:7]                                  # 10 + 7 = 17
    api = FakeApi({1: p1, 2: p2})
    result = _adapter("antar", api).crawl()
    assert len(result.listings) == 17 and result.complete and not result.anomaly
    assert result.pages_fetched == 2
    url, body = api.calls[0]
    assert url == "https://www.antarpropiedades.com.ar/api/properties"
    assert body["realEstateId"] == 12435 and body["options"]["page"] == 1
    assert api.calls[1][1]["options"]["page"] == 2              # only the page number changes


def test_crawl_is_incomplete_when_the_api_reports_more_than_we_collected():
    p1 = _page1("antar")
    p1["meta"].update(last_page=2, total=25)
    api = FakeApi({1: p1, 2: _shifted(p1, 1000, 2, total=25)})   # 20 of 25
    result = _adapter("antar", api).crawl()
    assert len(result.listings) == 20 and not result.complete
    assert "20 of the 25" in result.note                         # so nothing is delisted from a partial view


def test_a_site_that_ignores_the_page_number_stops_and_is_incomplete():
    p1 = _page1("bercovich")                                     # total 43, 5 pages
    api = FakeApi({n: p1 for n in range(1, 8)})
    result = _adapter("bercovich", api).crawl()
    assert len(result.listings) == 10 and not result.complete and len(api.calls) == 2


def test_an_error_on_a_later_page_keeps_page_one_but_is_not_complete():
    p1 = _page1("cohen")
    api = FakeApi({1: p1})                                       # page 2 -> 404 from the fake
    result = _adapter("cohen", api).crawl()
    assert len(result.listings) == 10 and not result.complete and "page 2 -> HTTP 404" in result.note


def test_the_first_page_failing_is_not_an_anomaly_but_gives_nothing():
    api = FakeApi({1: "{}"}, status=503)
    result = _adapter("antar", api).crawl()
    assert result.listings == [] and not result.complete and not result.anomaly and "HTTP 503" in result.note


def test_a_first_page_that_is_not_json_or_has_no_list_is_a_breakage():
    for body in ("<html>maintenance</html>", json.dumps({"error": "x"})):
        result = _adapter("antar", FakeApi({1: body})).crawl()
        assert result.anomaly and not result.complete


def test_an_empty_first_page_with_total_zero_is_a_legitimate_empty_catalog():
    empty = {"data": [], "meta": {"current_page": 1, "last_page": 1, "total": 0}}
    result = _adapter("antar", FakeApi({1: empty})).crawl()
    assert result.listings == [] and result.complete and not result.anomaly


def test_an_api_spec_must_declare_read_only():
    spec = copy.deepcopy(spec_for_host("antarpropiedades.com.ar"))
    spec["api"]["read_only"] = False
    adapter = GenericConfigAdapter(SimpleNamespace(base_url="https://x.example", platform="other"), FakeApi({}), spec=spec)
    with pytest.raises(ValueError, match="read_only"):
        adapter.crawl()


# --- helpers ----------------------------------------------------------------------------------------------

def test_template_fills_dotted_keys_and_gives_nothing_when_a_part_is_missing():
    item = {"code": 7, "realEstate": {"slug": "antar"}, "address": {"street": "Bulnes", "number": None}}
    assert _fill_template("/{realEstate.slug}-{code}", item) == "/antar-7"
    assert _fill_template("{address.street} {address.number}", item) == ""      # no half-built address


def test_set_path_creates_the_nested_dicts():
    body = {"options": {"page": 1}}
    _set_path(body, "options.page", 4)
    _set_path(body, "a.b.c", "x")
    assert body == {"options": {"page": 4}, "a": {"b": {"c": "x"}}}


# --- the transport: politeness is the same as for GET ---------------------------------------------------------

def _fetcher(handler):
    f = Fetcher(user_agent="PropertyWatcher/test (contact)", delay_seconds=0.0, max_retries=3)
    f._client = httpx.Client(transport=httpx.MockTransport(handler), headers={"User-Agent": f.user_agent})
    return f


def test_post_json_sends_the_honest_user_agent_and_the_json_body():
    seen = {}

    def handler(request):
        seen.update(method=request.method, ua=request.headers["user-agent"], body=json.loads(request.content),
                    ctype=request.headers["content-type"])
        return httpx.Response(200, json={"data": []})

    resp = _fetcher(handler).post_json("https://x.example/api/properties", {"realEstateId": 1})
    assert resp.status_code == 200
    assert seen == {"method": "POST", "ua": "PropertyWatcher/test (contact)", "body": {"realEstateId": 1},
                    "ctype": "application/json"}


def test_post_json_retries_transient_errors_like_get(monkeypatch):
    monkeypatch.setattr("watcher.fetch.fetcher.time.sleep", lambda s: None)
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(503) if len(calls) < 3 else httpx.Response(200, json={"data": []})

    assert _fetcher(handler).post_json("https://x.example/api/properties", {}).status_code == 200
    assert len(calls) == 3


def test_post_json_waits_between_requests(monkeypatch):
    sleeps = []
    monkeypatch.setattr("watcher.fetch.fetcher.time.sleep", lambda s: sleeps.append(s))
    f = Fetcher(user_agent="UA", delay_seconds=5.0)
    f._client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    f.post_json("https://x.example/a", {})
    f.post_json("https://x.example/b", {})
    assert sleeps and sleeps[-1] > 0                              # the second one waited out the gap


def test_robots_disallow_blocks_the_post_without_sending_it():
    posts = []

    class Robots:
        user_agent = "UA"

        def get(self, url, check_robots=True):
            return FakeResponse("User-agent: *\nDisallow: /api/\n")

        def post_json(self, url, payload):
            posts.append(url)
            return FakeResponse("{}")

    client = SiteClient(Robots(), SimpleNamespace(base_url="https://x.example", pk=None, robots_body="",
                                                  robots_checked_at=None))
    with pytest.raises(RobotsDisallowed):
        client.post_json("https://x.example/api/properties", {})
    assert posts == []


def test_robots_that_allow_the_endpoint_let_the_post_through():
    class Open:
        user_agent = "UA"

        def get(self, url, check_robots=True):
            return FakeResponse("User-agent: AhrefsBot\nDisallow: /\n")     # only other bots are blocked

        def post_json(self, url, payload):
            return FakeResponse('{"data": []}')

    client = SiteClient(Open(), SimpleNamespace(base_url="https://x.example", pk=None, robots_body="",
                                                robots_checked_at=None))
    assert client.post_json("https://x.example/api/properties", {}).status_code == 200


# --- end to end through add_sites_batch -----------------------------------------------------------------------

class BatchFetcher:
    """What add_sites_batch needs from a Fetcher: GET for robots/homepage, POST for the search."""

    def __init__(self, robots, pages):
        self.user_agent, self.robots, self.pages, self.posts = "PropertyWatcher/test", robots, pages, []

    def get(self, url, headers=None, check_robots=True, redirect_guard=None):
        if url.endswith("/robots.txt"):
            return FakeResponse(self.robots, 200 if self.robots else 404)
        return FakeResponse("<html><body>Antar Propiedades</body></html>")

    def post_json(self, url, payload):
        self.posts.append(url)
        return FakeResponse(json.dumps(self.pages[payload["options"]["page"]]))

    def close(self):
        pass


def _batch(monkeypatch, tmp_path, fetcher, auto_approve=True):
    from io import StringIO

    from django.core.management import call_command

    monkeypatch.setattr("watcher.management.commands.add_sites_batch.build_fetcher", lambda: fetcher)
    cfg = tmp_path / "batch.yaml"
    cfg.write_text('- {name: Antar, url: "https://www.antarpropiedades.com.ar", platform_hint: custom}\n', encoding="utf-8")
    out = StringIO()
    call_command("add_sites_batch", config=str(cfg), auto_approve=auto_approve, stdout=out)
    return out.getvalue()


@pytest.mark.django_db
def test_batch_onboards_an_api_site_enabled_and_on_probation(monkeypatch, tmp_path):
    from watcher.models import Site, SiteConfig

    page = _page1("antar")
    page["meta"].update(last_page=1, total=10)
    fetcher = BatchFetcher("User-agent: AhrefsBot\nDisallow: /\n", {1: page})
    out = _batch(monkeypatch, tmp_path, fetcher)
    assert "[       added] Antar" in out and "10 listings parsed" in out and "complete=True" in out
    site = Site.objects.get(base_url="https://www.antarpropiedades.com.ar")
    assert site.enabled and site.health.probation_runs_left == 3
    config = SiteConfig.objects.get(site=site)
    assert config.source_type == "structured" and config.spec["api"]["read_only"] is True
    assert fetcher.posts == ["https://www.antarpropiedades.com.ar/api/properties"]


@pytest.mark.django_db
def test_batch_rejects_an_api_site_whose_robots_forbid_the_endpoint(monkeypatch, tmp_path):
    from watcher.models import Site

    fetcher = BatchFetcher("User-agent: *\nDisallow: /api/\n", {1: _page1("antar")})
    out = _batch(monkeypatch, tmp_path, fetcher)
    assert "[    rejected] Antar" in out and "robots.txt disallows" in out
    assert fetcher.posts == [] and not Site.objects.exists()       # nothing was sent, nothing saved
