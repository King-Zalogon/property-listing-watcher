"""Config-driven sites capture the facts their cards show, with no extra request (Issue #449)."""
from decimal import Decimal
from types import SimpleNamespace

import pytest

from watcher.models import CatalogStage, Platform, Site
from watcher.platforms import catalog
from watcher.platforms.generic import GenericConfigAdapter
from watcher.platforms.site_specs import spec_for_host

from .conftest import FakeClient, fixture


def _cards(host, page):
    site = SimpleNamespace(base_url=f"https://{host}", platform="other")
    return GenericConfigAdapter(site, None, spec=spec_for_host(host)).parse_cards(fixture(page))


def test_label_and_value_in_sibling_elements():
    first, second = _cards("guimatpropiedades.com.ar", "guimat_venta.html")
    assert (first.bathrooms, second.bathrooms) == (1, 2)               # not "Cant. Pisos 11"
    assert first.expensas_ars == Decimal("229079") and first.disposition == "rear"
    assert first.main_photo_url.startswith("https://static.tokkobroker.com/w_pics/")   # not the site's icon
    assert first.attribute_sources["covered_m2"] == "card"


@pytest.mark.parametrize("host, page, field, expected", [
    ("raulpita.com", "raulpita_venta.html", "bathrooms", 6),
    ("marcoliniprop.com", "marcolini_resultados_venta.html", "age_years", 9),
    ("marcoliniprop.com", "marcolini_resultados_venta.html", "bathrooms", 9),
    ("ashardjian.com.ar", "ashardjian_ventadeptos.html", "age_years", 39),
    ("migliorisi.com.ar", "migliorisi_venta.html", "main_photo_url", 3),
    ("aranalfe.com", "aranalfe_venta.html", "bathrooms", 0),           # "0 M² Baños": no count can be trusted
])
def test_coverage_on_saved_pages(host, page, field, expected):
    assert sum(getattr(pl, field) not in (None, "") for pl in _cards(host, page)) == expected


HTML = """<div class="c"><a href="/p/{i}">Venta</a><b>USD 90.000</b>{extra}</div>"""
SPEC = {"source_type": "selectors", "card_selector": "div.c",
        "enumeration": {"index_urls": ["/"], "operation": "sale", "pagination": {"type": "none"}},
        "fields": {"publication_id": {"source": "selector_attr", "selector": "a", "attr": "href", "regex": r"(\d+)"},
                   "canonical_url": {"source": "selector_attr", "selector": "a", "attr": "href", "absolute_url": True},
                   "price": {"source": "selector_text", "selector": "b", "transform": "price_amount"},
                   "currency": {"source": "selector_text", "selector": "b", "transform": "currency"}}}


def _one(extra, spec=SPEC):
    site = SimpleNamespace(base_url="https://x.example", platform="other")
    (listing,) = GenericConfigAdapter(site, None, spec=spec).parse_cards(HTML.format(i=7, extra=extra))
    return listing


def test_bedrooms_are_not_ambientes_but_ambientes_and_surfaces_fill_a_gap():
    assert _one("<p>2 dormitorios</p>").rooms is None
    listing = _one("<p>3 ambientes</p><p>Superficie total: 60 m²</p>")
    assert (listing.rooms, listing.total_m2, listing.surface_kind) == (3, Decimal("60"), "total")


def test_what_the_spec_reads_wins_and_no_text_is_kept():
    spec = {**SPEC, "fields": {**SPEC["fields"], "rooms": {"source": "const", "value": 2}}}
    listing = _one("<p>Hermoso piso con balcon, 4 ambientes</p>", spec)
    assert listing.rooms == 2 and listing.balcony is True
    assert "hermoso" not in repr(listing).lower()


@pytest.mark.django_db
def test_pages_staged_by_an_older_parser_are_read_again(monkeypatch):
    site = Site.objects.create(name="s", base_url="https://x.example", platform=Platform.OTHER)
    client = FakeClient({"https://x.example/": HTML.format(i=7, extra="<p>1 baño</p>")})
    adapter = GenericConfigAdapter(site, client, spec=SPEC)
    monkeypatch.setattr(catalog, "REVISION", catalog.REVISION - 1)
    catalog.walk(adapter)
    assert CatalogStage.objects.filter(site=site).exists()
    monkeypatch.undo()
    assert catalog.Journal(adapter).previous == []
