"""Issue #297: Cavallari's cards carry no property type, so every listing failed the item contract and
the site paused. The type is read once per listing from the detail page, through a reviewed patch
merged onto whatever spec the owner's database stores (``site_specs.SPEC_PATCHES``).

The fixtures are BUILT from the issue's evidence (the site is unreachable from the dev sandbox)."""
from decimal import Decimal
from types import SimpleNamespace

import pytest

from watcher.models import (
    ConfigProposal,
    Listing,
    ListingStatus,
    Observation,
    Operation,
    Platform,
    Site,
    SiteConfig,
    SiteHealth,
)
from watcher.platforms.generic import GenericConfigAdapter, _t_property_type_label
from watcher.platforms.site_specs import SPEC_PATCHES, patched_spec
from watcher.services import config_repair
from watcher.services.ingest import ingest_site
from watcher.services.run_quality import assess

from .conftest import FakeClient, FakeResponse, fixture

BASE = "https://www.cavallaripropiedades.com.ar"
HOST = "cavallaripropiedades.com.ar"
INDEX = BASE + "/index.php/properties/sale"

# What a synthesized config for the catalog looks like: right, except that it has no type to read.
STORED_SPEC = {
    "source_type": "selectors",
    "enumeration": {"mode": "index_pages", "index_urls": ["/index.php/properties/sale"], "operation": "sale",
                    "pagination": {"type": "none"}},
    "card_selector": "div.property-item",
    "fields": {
        "publication_id": {"source": "selector_attr", "selector": "a.property-link", "attr": "href",
                           "regex": r"/property/(\d+)/"},
        "canonical_url": {"source": "selector_attr", "selector": "a.property-link", "attr": "href",
                          "absolute_url": True},
        "address_block": {"source": "selector_text", "selector": "h3.property-title"},
        "neighborhood": {"source": "selector_text", "selector": "span.property-zone", "transform": "neighborhood"},
        "price": {"source": "selector_text", "selector": "span.property-price", "transform": "price_amount"},
        "currency": {"source": "selector_text", "selector": "span.property-price", "transform": "currency"},
    },
}

# Detail pages: the published type of each listing; "Otro" is no known type, so that one stays out.
TYPES = {"138": "Casa", "137": "PH", "136": "Departamento", "135": "Departamento", "133": "PH",
         "131": "Casa", "130": "PH", "128": "Casa", "127": "Departamento", "125": "Otro"}


def _routes(types=TYPES):
    routes = {INDEX: fixture("cavallari_catalog_built.html")}
    detail = fixture("cavallari_detail_built.html")
    for pid, slug in (("138", "3_de_febrero_3641"), ("137", "segurola_1786"), ("136", "almafuerte_3597"),
                      ("135", "uriburu_616"), ("133", "virrey_loreto_3663"), ("131", "nueva_york_4120"),
                      ("130", "cuenca_3450"), ("128", "marcos_sastre_3901"), ("127", "chivilcoy_2810"),
                      ("125", "lope_de_vega_1450")):
        page = detail.replace("<strong>Tipo de propiedad:</strong> PH", f"<strong>Tipo de propiedad:</strong> {types[pid]}")
        routes[f"{BASE}/index.php/property/{pid}/en/{slug}"] = page
    return routes


def _crawl(spec, client=None):
    client = client or FakeClient(_routes())
    site = SimpleNamespace(base_url=BASE, platform="other")
    return GenericConfigAdapter(site, client, spec=spec).crawl(), client


@pytest.mark.parametrize("label, expected", [
    ("PH Operación: Venta", "PH"), ("Departamento 3 ambientes", "Departamento"), ("Casas", "Casa"),
    ("Apartment", "Departamento"), ("Lote", "Terreno"), ("Local comercial", "Local"), ("Dúplex", "Departamento"),
    ("Otro", ""), ("", ""), ("phx", ""), ("Todos", ""),
])
def test_a_published_type_label_maps_to_the_vocabulary_and_nothing_else(label, expected):
    assert _t_property_type_label(label) == expected


def test_before_the_fix_every_listing_violates_the_contract_and_the_report_says_why():
    result, _ = _crawl(STORED_SPEC)
    assert len(result.listings) == 10 and result.complete
    quality = assess(result.listings)
    assert quality.verdict == "failed" and not quality.accepted
    assert all("missing property_type" in s for s in quality.samples)
    # Coverage over accepted rows is 0% for every field; over what was parsed it shows the gap.
    assert quality.metrics["type_coverage"] == quality.metrics["price_coverage"] == 0.0
    assert quality.metrics["parsed_coverage"] == {"price": 1.0, "area": 0.0, "location": 1.0, "type": 0.0}


def test_the_patch_reads_the_type_from_the_detail_page_once_per_listing():
    spec = patched_spec(HOST, STORED_SPEC)
    assert spec["fields"] == STORED_SPEC["fields"]          # the stored spec is kept as it is
    result, client = _crawl(spec)
    by = {pl.publication_id: pl for pl in result.listings}
    assert by["137"].property_type == "PH" and by["138"].property_type == "Casa"
    assert by["136"].property_type == "Departamento"      # not the search form's first option
    assert by["125"].property_type == ""                  # unknown label: no type invented
    assert len([u for u in client.calls if "/property/" in u]) == 10
    quality = assess(result.listings)
    assert quality.verdict == "suspect" and len(quality.accepted) == 9
    assert quality.samples == ["125 (missing property_type)"]


def test_the_patch_merges_into_an_existing_detail_fetch_and_is_idempotent():
    stored = {**STORED_SPEC, "detail_fetch": {"enabled": True, "only_if_missing": ["covered_m2"],
                                              "fields": {"covered_m2": {"source": "card_text", "regex": "x"}}}}
    spec = patched_spec(HOST, stored)
    assert spec["detail_fetch"]["only_if_missing"] == ["covered_m2", "property_type"]
    assert set(spec["detail_fetch"]["fields"]) == {"covered_m2", "property_type"}
    assert patched_spec(HOST, spec) == spec
    assert patched_spec("www." + HOST, STORED_SPEC) == patched_spec(HOST, STORED_SPEC)
    assert patched_spec("other.example", STORED_SPEC) is None
    assert HOST in SPEC_PATCHES


# -- the owner's database: an older persisted config, a paused site -------------------------------

class _Fetcher:
    user_agent = "PropertyWatcher-test"

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def get(self, url, headers=None, check_robots=True, redirect_guard=None):
        self.calls.append(url)
        body = self.routes.get(url)
        return FakeResponse(body) if body is not None else FakeResponse("", status_code=404)


@pytest.fixture
def paused(db):
    site = Site.objects.create(name="Cavallari", base_url=BASE, platform=Platform.OTHER)
    SiteConfig.objects.create(site=site, spec=STORED_SPEC, selector_origin=SiteConfig.Origin.INDUCED)
    SiteHealth.objects.create(site=site, paused=True, parse_anomaly=True,
                              note="quality failed: 10/10 listings violate the normalized item contract")
    return site


def test_the_repair_proposes_the_patched_stored_spec_and_applies_it(paused):
    assert config_repair.needs_repair(paused)
    proposal, msg = config_repair.propose_repair(paused, _Fetcher(_routes()))
    assert proposal is not None, msg
    assert proposal.reviewed and proposal.spec == patched_spec(HOST, STORED_SPEC)
    assert proposal.complete and proposal.quality.ok, proposal.quality.failures
    assert config_repair.safe_to_auto_apply(proposal)
    config_repair.apply_proposal(proposal)
    health = SiteHealth.objects.get(site=paused)
    assert not health.paused and health.probation_runs_left > 0     # resumes on probation
    assert SiteConfig.objects.get(site=paused).spec == proposal.spec
    assert config_repair._reviewed_spec(paused) is None              # already applied: no repair loop
    assert proposal.status == ConfigProposal.Status.APPLIED


def test_the_repaired_site_ingests_typed_listings_and_drops_the_unknown_one(paused):
    paused.config.spec = patched_spec(HOST, STORED_SPEC)
    paused.config.save()
    SiteHealth.objects.filter(site=paused).update(paused=False, parse_anomaly=False)
    report = ingest_site(paused, client=FakeClient(_routes()))
    assert report.quality_verdict == "suspect" and not report.anomaly
    assert dict(Listing.objects.filter(site=paused).values_list("publication_id", "property_type"))["137"] == "PH"
    assert not Listing.objects.filter(site=paused, publication_id="125").exists()
    assert "all 10 parsed: coverage price/area/location/type=100%/0%/100%/90%" in report.note
    # The next run reuses the stored type: no detail page is fetched again.
    client = FakeClient(_routes())
    ingest_site(paused, client=client)
    assert [u for u in client.calls if "/property/" in u] == [
        u for u in client.calls if "/property/125/" in u]


def test_a_run_failing_the_contract_writes_delists_and_alerts_nothing(paused, settings):
    SiteHealth.objects.filter(site=paused).update(paused=False, parse_anomaly=False)
    li = Listing.objects.create(site=paused, publication_id="999", canonical_url=f"{BASE}/index.php/property/999/en/x",
                                operation_type=Operation.SALE, property_type="PH", consecutive_misses=settings.WATCHER["DELIST_AFTER_MISSES"])
    Observation.objects.create(listing=li, native_price=Decimal("100000"), native_currency="USD")
    report = ingest_site(paused, client=FakeClient(_routes()))
    assert report.anomaly and report.quality_verdict == "failed"
    assert not report.new_listings and not report.delisted and not report.price_changes
    li.refresh_from_db()
    assert li.status == ListingStatus.ACTIVE and Listing.objects.filter(site=paused).count() == 1
    assert Observation.objects.filter(listing__site=paused).count() == 1
    assert SiteHealth.objects.get(site=paused).paused
    assert "all 10 parsed: coverage price/area/location/type=100%/0%/100%/0%" in report.note
