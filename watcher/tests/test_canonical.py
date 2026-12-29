"""The normalize step between adapters and quality checks (Issue #448)."""
from copy import deepcopy
from decimal import Decimal
from importlib import import_module

import pytest
from django.apps import apps

from watcher.models import Currency, Listing, ListingEvent, Observation, Operation, Platform, Site
from watcher.normalize import canonical_property_type
from watcher.platforms.base import CrawlResult, ParsedListing
from watcher.platforms.canonical import canonicalize
from watcher.services import ingest
from watcher.services.run_quality import assess


def _pl(pid="1", **overrides):
    return ParsedListing(**{**dict(
        publication_id=pid, canonical_url=f"https://x.example/{pid}", operation_type=Operation.SALE,
        property_type="Departamento", neighborhood="Palermo", address_block="Niceto Vega 5600",
        native_price=Decimal("120000"), native_currency=Currency.USD, covered_m2=None,
        total_m2=Decimal("50"), rooms=2, surface_kind="total"), **overrides})


@pytest.mark.parametrize("label, expected", [
    # every spelling found on the saved pages of the supported sites (2026-12-29)
    ("Departamento", "Departamento"), ("Depto", "Departamento"), ("DEPTO", "Departamento"),
    ("Monoambiente", "Departamento"), ("Terrenos", "Terreno"), ("Terreno/Fracción/Loteo Terrenos", "Terreno"),
    ("Oficina Comercial", "Oficina"), ("Cochera Individual", "Cochera"), ("COCHERA", "Cochera"),
    ("cochera", "Cochera"), ("Galpón", "Galpón"), ("PH", "PH"), ("Casa", "Casa"),
    ("Locales", "Local"), ("  Casa   en  venta ", "Casa"), ("ph", "PH"),
    # not certain: a type of its own, in the site's words
    ("Departamento tipo casa", "Departamento tipo casa"), ("Casa quinta", "Casa quinta"),
    ("Dúplex", "Dúplex"), ("Fondo de Comercio", "Fondo de Comercio"), ("Edificio de oficinas", "Edificio de oficinas"),
    ("Localidad", "Localidad"), ("FONDO DE COMERCIO", "Fondo de comercio"), ("PH DÚPLEX", "PH dúplex"),
    ("", ""), (None, ""),
])
def test_canonical_property_type(label, expected):
    assert canonical_property_type(label) == expected
    assert canonical_property_type(expected) == expected


def test_the_published_type_is_kept_and_a_second_pass_changes_nothing():
    pl = canonicalize(_pl(property_type="MONOAMBIENTE", rooms=None, address_block="Pringles  al 1000 "))
    assert (pl.property_type, pl.property_type_published, pl.rooms) == ("Departamento", "MONOAMBIENTE", 1)
    assert pl.address_block == "Pringles al 1000"
    assert canonicalize(deepcopy(pl)) == pl


@pytest.mark.parametrize("price, currency, operation, kept", [
    ("1", Currency.USD, Operation.SALE, False), ("999", Currency.ARS, Operation.SALE, False),
    ("1000", Currency.USD, Operation.SALE, True), ("500", Currency.USD, Operation.RENT, True),
])
def test_a_consultar_placeholder_is_no_price(price, currency, operation, kept):
    pl = canonicalize(_pl(native_price=Decimal(price), native_currency=currency, operation_type=operation))
    assert (pl.native_price, pl.native_currency) == ((Decimal(price), currency) if kept else (None, ""))


def test_zero_surface_and_rooms_mean_not_published():
    pl = canonicalize(_pl(covered_m2=Decimal("0"), total_m2=Decimal("50"), surface_kind="covered", rooms=0))
    assert (pl.covered_m2, pl.total_m2, pl.surface_kind, pl.rooms) == (None, Decimal("50"), "total", None)
    pl = canonicalize(_pl(total_m2=Decimal("0")))
    assert (pl.total_m2, pl.surface_kind) == (None, "unknown")


def test_it_repairs_nothing_the_quality_checks_must_see():
    rows = [canonicalize(_pl("zero", native_price=Decimal("0"))), canonicalize(_pl("untyped", property_type="")),
            canonicalize(_pl("m2", total_m2=Decimal("-3"))), canonicalize(_pl("kind", surface_kind="bogus"))]
    assert assess(rows).metrics["invalid_count"] == 4


@pytest.fixture
def site(db):
    return Site.objects.create(name="s", base_url="https://x.example", platform=Platform.OTHER)


def test_ingest_stores_the_shared_type_and_logs_no_change_between_spellings(site, monkeypatch):
    class Stub:
        rows = [_pl(str(i), property_type="Depto") for i in range(4)] + [_pl("9", native_price=Decimal("1"))]

        def crawl(self):
            return CrawlResult(listings=deepcopy(self.rows), complete=True, pages_fetched=1)

    monkeypatch.setattr(ingest, "build_adapter", lambda site, client: Stub())
    ingest.ingest_site(site, client=object())
    listing = Listing.objects.get(publication_id="0")
    assert (listing.property_type, listing.property_type_published) == ("Departamento", "Depto")
    assert Observation.objects.get(listing__publication_id="9").native_price is None

    Stub.rows = [_pl(str(i), property_type="DEPARTAMENTOS") for i in range(4)] + [_pl("9")]
    report = ingest.ingest_site(site, client=object())
    listing.refresh_from_db()
    assert (listing.property_type, listing.property_type_published) == ("Departamento", "DEPARTAMENTOS")
    assert report.price_changes == []                                  # "consultar" -> a price is no raise
    assert not ListingEvent.objects.filter(kind=ListingEvent.Kind.ATTRIBUTE).exists()


def test_the_migration_converts_stored_types_and_can_be_undone(site):
    module = import_module("watcher.migrations.0048_canonical_property_type")
    for pid, label in enumerate(["Depto", "DEPTO", "Dúplex", ""]):
        Listing.objects.create(site=site, publication_id=str(pid), canonical_url="https://x.example",
                               operation_type=Operation.SALE, property_type=label)

    def stored():
        return list(Listing.objects.order_by("publication_id").values_list("property_type", "property_type_published"))

    module.convert(apps, None)
    assert stored() == [("Departamento", "Depto"), ("Departamento", "DEPTO"), ("Dúplex", "Dúplex"), ("", "")]
    module.convert(apps, None)
    assert stored()[0] == ("Departamento", "Depto")                    # a second run keeps the published words
    module.restore(apps, None)
    assert [row[0] for row in stored()] == ["Depto", "DEPTO", "Dúplex", ""]
