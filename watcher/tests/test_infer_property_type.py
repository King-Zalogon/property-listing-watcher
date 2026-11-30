"""Conservative property_type fallback when a site publishes no type field.

Quality gate context: listings without property_type violate the normalized item
contract (limit 10%) and pause the site. The fallback reads title / URL slug / card
text in memory only (descriptions are never stored) and stays empty when ambiguous."""
import json
from types import SimpleNamespace

import pytest

from watcher.normalize import infer_property_type
from watcher.platforms.generic import GenericConfigAdapter
from watcher.platforms.site_specs import spec_for_host
from watcher.platforms.xintel import XintelAdapter

from .conftest import fixture


@pytest.mark.parametrize("text,expected", [
    ("Departamento 3 ambientes en Palermo", "Departamento"),
    ("Depto. 1 Amb. Divisible", "Departamento"),
    ("Dpto 2 amb luminoso", "Departamento"),
    ("Monoambiente a estrenar", "Departamento"),
    ("Semipiso 3 Amb. C/dependencia", "Departamento"),
    ("Piso de 2 Dorm C/dep. y Coch.", "Departamento"),
    ("PH al frente con terraza", "PH"),
    ("Casa de 4 ambientes con jardin", "Casa"),
    ("Local comercial sobre avenida", "Local"),
    ("Oficina en piso alto", "Oficina"),
    ("Lote de 300 m2", "Terreno"),
    ("Terreno en esquina", "Terreno"),
    ("Cochera cubierta en planta baja", "Cochera"),
    ("Departamento con cochera", "Departamento"),
    ("2 ambientes en 1° piso, a pasos de Av. San Martín", "Departamento"),
    ("DEPARTAMENTO MONOAMBIENTE DIVISIBLE", "Departamento"),
])
def test_infers_clear_signals(text, expected):
    assert infer_property_type(text) == expected


@pytest.mark.parametrize("text", [
    "", None, "Oportunidad unica en Palermo", "Casa o departamento a elegir",
    "Departamento y local comercial", "Espacio guardacoches en Paternal", "Casanova 1200",
])
def test_ambiguous_or_no_signal_stays_empty(text):
    assert infer_property_type(text) == ""


def test_url_slug_is_read():
    assert infer_property_type("https://x.com.ar/inmueble/departamento-2-ambientes-venta-almagro") == "Departamento"


def test_first_source_with_a_signal_wins_and_ambiguity_stops_the_search():
    assert infer_property_type("sin senal", "Casa en venta") == "Casa"
    assert infer_property_type("Casa o PH", "Departamento") == ""


def _site_adapter(host):
    site = SimpleNamespace(base_url=f"https://{host}", platform="other")
    return GenericConfigAdapter(site, None, spec=spec_for_host(host))


def test_beigel_fixture_listings_get_a_type():
    cards = _site_adapter("beigel.com.ar").parse_cards(fixture("beigel_comprar.html"))
    assert cards and all(c.property_type for c in cards)


def test_desimone_fixture_untyped_listings_only_get_a_type_with_a_clear_signal():
    cards = _site_adapter("desimonegrillo.com.ar").parse_cards(fixture("desimonegrillo_venta.html"))
    by_id = {c.publication_id: c for c in cards}
    assert by_id["7970658"].property_type == ""             # "Espacio guardacoches": no clear type
    assert by_id["7835782"].property_type == "Departamento"  # "2 ambientes en 1° piso"
    for pub in ("7959699", "7985195"):
        assert by_id[pub].property_type == ""                # no signal in the card: left empty


def test_migliorisi_fixture_listings_get_a_type():
    cards = _site_adapter("migliorisi.com.ar").parse_cards(fixture("migliorisi_venta.html"))
    assert cards and all(c.property_type for c in cards)


def test_xintel_missing_tipo_falls_back_to_slug_without_overriding_a_real_value():
    fichas = json.loads(fixture("xintel_bonillo_page0.json"))["resultado"]["fichas"]
    raw = dict(fichas[0])
    site = SimpleNamespace(base_url="https://bonillo.example", platform="xintel", site_config={})
    adapter = XintelAdapter(site, SimpleNamespace(fetcher=None))
    typed = adapter._build_listing(raw)
    raw["tipo"] = ""
    raw["amigable"] = "/propiedad/venta/ph-3-ambientes-con-patio-" + str(raw["in_fic"])
    untyped = adapter._build_listing(raw)
    assert typed.property_type
    assert untyped.property_type == "PH"
