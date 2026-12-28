"""Issue #150: the JSON catalog API read with a plain GET (campitelliinmuebles.com.ar left Tokko), and the
repair path that installs the hand-reviewed spec registered for a host."""
import copy
import json
from types import SimpleNamespace

import pytest
from django.utils import timezone

from watcher.models import ConfigProposal, Listing, Operation, Platform, Site, SiteConfig, SiteHealth
from watcher.platforms.generic import GenericConfigAdapter
from watcher.platforms.site_specs import spec_for_host
from watcher.services import config_repair, site_quality
from watcher.services.ingest import build_adapter

from .conftest import FakeResponse, fixture

HOST = "campitelliinmuebles.com.ar"
BASE = f"https://{HOST}"
API = f"{BASE}/api/proxy.php?operacion=V&per_page=18&page="


def _page1():
    return json.loads(fixture("campitelli_api_p1.json"))


def _shifted(page, offset, current, total=None, last=None):
    out = copy.deepcopy(page)
    for item in out["data"]:
        item["id"] += offset
    out["current_page"] = current
    if total is not None:
        out["total"] = total
    if last is not None:
        out["last_page"] = last
    return out


class FakeGet:
    """Stand-in for SiteClient.get: serves API pages by the page number in the URL."""

    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get(self, url):
        self.calls.append(url)
        body = self.pages.get(int(url.rsplit("page=", 1)[1]))
        return FakeResponse("", status_code=404) if body is None else FakeResponse(json.dumps(body))


def _adapter(client, spec=None):
    return GenericConfigAdapter(SimpleNamespace(base_url=BASE, platform="other"), client,
                                spec=spec or spec_for_host(HOST))


def test_spec_is_a_registered_get_api_for_sales():
    spec = spec_for_host(HOST)
    assert spec["api"]["method"] == "GET" and spec["api"]["query"]["operacion"] == "V"
    assert spec_for_host("www." + HOST) is not None


def test_real_page_parses_into_clean_listings_that_pass_the_gates():
    result = _adapter(FakeGet({1: _page1()})).crawl()
    assert (result.complete, result.anomaly, result.pages_fetched) == (True, False, 1)
    assert len(result.listings) == 17 and all(pl.has_core_fields() for pl in result.listings)
    first = result.listings[0]
    assert (first.publication_id, first.property_type, first.neighborhood) == ("CTE92", "Departamento", "Belgrano")
    assert (str(first.native_price), first.native_currency, str(first.covered_m2), first.rooms) == (
        "49000", "USD", "19", 1)
    assert first.canonical_url == f"{BASE}/ficha.php?ficha=CTE92"
    assert site_quality.assess(result.listings, BASE).ok
    # garages and lots are in the data: they are for the search's property types to filter
    assert {pl.property_type for pl in result.listings} >= {"Cochera", "Lote", "Departamento"}


def test_pages_are_requested_with_get_and_the_page_number_in_the_query():
    page1 = _shifted(_page1(), 0, 1, total=34, last=2)
    page2 = _shifted(_page1(), 1000, 2, total=34, last=2)
    client = FakeGet({1: page1, 2: page2})
    result = _adapter(client).crawl()
    assert client.calls == [API + "1", API + "2"]
    assert len(result.listings) == 34 and result.complete


def test_a_short_collection_is_incomplete_and_never_delists():
    page1 = _shifted(_page1(), 0, 1, total=40, last=2)
    result = _adapter(FakeGet({1: page1})).crawl()          # page 2 answers 404
    assert result.complete is False and "HTTP 404" in result.note     # page 2 never came: nothing may be delisted


def test_a_page_that_is_not_json_is_a_breakage():
    result = _adapter(FakeGet({1: "<html>maintenance</html>"})).crawl()
    assert result.anomaly is True


def test_an_unknown_method_is_refused_and_post_still_needs_read_only():
    spec = spec_for_host(HOST)
    spec["api"]["method"] = "DELETE"
    with pytest.raises(ValueError):
        _adapter(FakeGet({}), spec).crawl()
    post = copy.deepcopy(spec_for_host("antarpropiedades.com.ar"))
    del post["api"]["read_only"]
    with pytest.raises(ValueError):
        GenericConfigAdapter(SimpleNamespace(base_url="https://x", platform="other"), None, spec=post).crawl()


# --- repair installs the reviewed spec ------------------------------------------------------------------

class _Fetcher:
    user_agent = "PropertyWatcher-test"

    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get(self, url, headers=None, check_robots=True, redirect_guard=None):
        self.calls.append(url)
        body = self.pages.get(url)
        return FakeResponse(body) if body is not None else FakeResponse("", status_code=404)

    def close(self):
        pass


def _old_tokko_site():
    site = Site.objects.create(name="Campitelli", base_url=BASE, platform=Platform.TOKKO)
    SiteHealth.objects.create(site=site, paused=True, parse_anomaly=True, note="no cards parsed")
    for pid in ("7000001", "7000002", "7000003"):          # the old Tokko ids: the new API cannot match them
        Listing.objects.create(site=site, publication_id=pid, canonical_url=f"{BASE}/p/{pid}",
                               operation_type=Operation.SALE, first_seen=timezone.now())
    return site


@pytest.mark.django_db
def test_repair_proposes_the_reviewed_spec_and_applies_it_though_the_ids_changed():
    site = _old_tokko_site()
    fetcher = _Fetcher({API + "1": json.dumps(_page1())})
    proposal, msg = config_repair.propose_repair(site, fetcher)
    assert proposal is not None, msg
    assert proposal.spec == spec_for_host(HOST) and proposal.listings == 17
    assert (proposal.known, proposal.found_again) == (3, 0)
    assert all(not url.endswith("/") or "api" in url for url in fetcher.calls)   # no homepage fetch: the spec is known
    assert config_repair.safe_to_auto_apply(proposal)
    config_repair.apply_proposal(proposal)
    site.refresh_from_db()
    assert site.platform == Platform.OTHER and SiteConfig.objects.get(site=site).spec == spec_for_host(HOST)
    assert isinstance(build_adapter(site, FakeGet({1: _page1()})), GenericConfigAdapter)
    assert ConfigProposal.objects.get().status == ConfigProposal.Status.APPLIED
    assert SiteHealth.objects.get(site=site).paused is False


@pytest.mark.django_db
def test_a_site_already_running_the_reviewed_spec_gets_no_reviewed_proposal():
    site = _old_tokko_site()
    SiteConfig.objects.create(site=site, spec=spec_for_host(HOST), source_type="structured")
    assert config_repair._reviewed_spec(site) == spec_for_host(HOST)  # Tokko still wins dispatch
    site.platform = Platform.OTHER
    assert config_repair._reviewed_spec(site) is None
