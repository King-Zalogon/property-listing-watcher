from decimal import Decimal
from types import SimpleNamespace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from watcher.normalize import parse_price
from watcher.platforms.attributes import (
    AMENITIES,
    attribute_coverage,
    extract_attributes,
    parse_floor,
    parse_rooms_from_text,
)
from watcher.platforms.pixel import PixelAdapter
from watcher.platforms.tokko import TokkoAdapter

from .conftest import fixture


def _pixel_cards(site, name):
    cards = PixelAdapter(site, client=None).parse_cards(fixture(name))
    return {card.publication_id: card for card in cards}


def test_tokko_structured_attributes_win_over_description(fake_site):
    cards = TokkoAdapter(fake_site, client=None).parse_cards(fixture("tokko_civile_comprar.html"))
    card = next(item for item in cards if item.publication_id == "11098601")

    # Tokko JSON says 160000; the prose repeats a rounded 150000 estimate.
    assert card.expensas_ars == Decimal("160000")
    assert card.total_m2 == Decimal("44.62")
    assert card.covered_m2 == Decimal("42.41")
    assert card.bathrooms == 1
    assert card.floor == "13"
    assert card.disposition == "rear"
    assert card.orientation == "SE"
    assert card.apto_credito is True
    assert card.attribute_sources["expensas_ars"] == "structured"
    assert card.attribute_sources["apto_credito"] == "description"
    assert card.main_photo_url.startswith("https://static.tokkobroker.com/pictures/")
    assert not hasattr(card, "description")


def test_tokko_theme_c_uses_visible_specs_and_prose(fake_site):
    cards = TokkoAdapter(fake_site, client=None).parse_cards(fixture("tokko_theme_c_beit.html"))
    card = next(item for item in cards if item.publication_id == "7547068")

    assert card.balcony is True
    assert card.a_estrenar is True
    assert card.attribute_sources["balcony"] == "structured"
    assert card.attribute_sources["a_estrenar"] == "description"
    assert card.main_photo_url.startswith("https://static.tokkobroker.com/")


def test_pixel_attributes_and_photo_url_are_extracted_without_image_download():
    site = SimpleNamespace(base_url="https://mandiapropiedades.com", site_config={"user_id": "600"})
    card = _pixel_cards(site, "mandia_sale_p1.html")["63641"]

    assert card.balcony is True
    assert card.terrace is True
    assert card.bathrooms == 1
    assert card.main_photo_url.startswith("https://mandiapropiedades.com/uploads/")
    assert card.attribute_sources["main_photo_url"] == "image"


def test_explicit_negative_values_remain_false_and_amenities_are_closed():
    values, sources = extract_attributes(
        text="Sin cochera. No apto a crédito. Balcón: No. Amenities: No.",
        base_url="https://example.test",
    )
    assert values["garage"] is False
    assert values["apto_credito"] is False
    assert values["balcony"] is False
    assert values["amenities"] == []
    assert sources["garage"] == "description"
    assert set(AMENITIES) == {
        "air_conditioning", "elevator", "gym", "grill", "heating", "jacuzzi",
        "laundry", "playroom", "pool", "quincho", "sauna", "security_24h",
        "solarium", "sports_court", "sum",
    }
    unknown, unknown_sources = extract_attributes(structured={"amenities": "Rooftop lounge"})
    assert "amenities" not in unknown
    assert "amenities" not in unknown_sources


def test_floor_parsing_handles_portal_ordinals():
    assert parse_floor("3er piso") == "3"
    assert parse_floor("Décimo tercer piso al contrafrente") == "13"
    assert parse_floor("planta baja") == "PB"
    assert parse_floor("2do subsuelo") == "SS2"
    assert parse_floor("edificio de 15 pisos") == ""


def test_issue_examples_are_parsed():
    assert parse_price("U$S 78.500") == (Decimal("78500"), "USD")
    assert parse_price("78,5K")[0] == Decimal("78500")
    assert parse_rooms_from_text("2 amb") == 2
    assert parse_floor("3er piso") == "3"
    values, _ = extract_attributes(text="Departamento a estrenar")
    assert values["a_estrenar"] is True
    values, _ = extract_attributes(text="$ 95.000 expensas")
    assert values["expensas_ars"] == Decimal("95000")


def test_attribute_coverage_counts_explicit_false_as_present():
    listing = SimpleNamespace(
        has_core_fields=lambda: True,
        expensas_ars=None,
        age_years=None,
        a_estrenar=False,
        garage=None,
        balcony=None,
        terrace=None,
        floor="",
        disposition="",
        orientation="",
        apto_credito=None,
        amenities=None,
        covered_m2=None,
        total_m2=Decimal("50"),
        rooms=2,
        bathrooms=None,
        main_photo_url="",
    )
    result = attribute_coverage([listing])
    assert result["a_estrenar"] == {"present": 1, "total": 1, "percent": 100.0}
    assert result["total_m2"] == {"present": 1, "total": 1, "percent": 100.0}
    assert result["expensas_ars"]["present"] == 0


@given(st.integers(min_value=0, max_value=999_999_999))
def test_price_parser_property_argentine_thousands(value):
    grouped = f"{value:,}".replace(",", ".")
    assert parse_price(f"U$S {grouped}") == (Decimal(value), "USD")


@given(st.integers(min_value=0, max_value=999), st.integers(min_value=0, max_value=9))
def test_price_parser_property_k_shorthand(whole, tenth):
    amount = Decimal(whole) + Decimal(tenth) / 10
    assert parse_price(f"{whole},{tenth}K")[0] == amount * 1000


@given(st.integers(min_value=0, max_value=30))
def test_rooms_parser_property_ambiente_labels(rooms):
    assert parse_rooms_from_text(f"{rooms} amb") == rooms


@given(st.integers(min_value=0, max_value=999_999))
def test_expensas_parser_property_argentine_grouping(amount):
    grouped = f"{amount:,}".replace(",", ".")
    values, _ = extract_attributes(text=f"Expensas: $ {grouped}")
    assert values["expensas_ars"] == Decimal(amount)


@given(st.integers(min_value=1, max_value=99))
def test_floor_parser_property_degree_suffix(floor):
    assert parse_floor(f"{floor}° piso") == str(floor)


# --- counts and labels (Issue #449) --------------------------------------------------------------

@pytest.mark.parametrize("text, bathrooms, garage", [
    ("Hab. 3 | Baños. 1 | Cocheras. 0", 1, False),
    ("Hab. 3 Baños. 1 Cocheras. 2", 1, True),                 # the label's own number, not its neighbour's
    ("2 Dormitorios 1 Baño 1 Garage 63 m²", 1, True),
    ("Cant. Pisos 11 | Baños 1", 1, None),
    ("1 Dormitorio 1 Baño 60 m²", 1, None),
    ("Baño 60 m²", None, None),
    ("100.00 | 0 | M | 2 | Baños", None, None),               # the 2 is the one of m²
    ("sin cochera", None, False),
    ("Departamento con cochera", None, True),
])
def test_a_count_belongs_to_its_own_label(text, bathrooms, garage):
    values, _ = extract_attributes(text=text)
    assert (values.get("bathrooms"), values.get("garage")) == (bathrooms, garage)


@pytest.mark.parametrize("text, expected", [
    ("Este departamento tiene 2 ambientes", None), ("Zona norte, a metros de Barrio Norte", None),
    ("Acceso oeste", None), ("Orientación: Noreste", "NE"), ("orientado al sur", "S"),
    ("con orientacion noreste - ambientes amplios", "NE"),
])
def test_a_compass_word_needs_an_orientation_context(text, expected):
    assert extract_attributes(text=text)[0].get("orientation") == expected


def test_contra_frente_is_not_front():
    assert extract_attributes(text="Contra frente luminoso")[0]["disposition"] == "rear"
    assert extract_attributes(text="Al frente")[0]["disposition"] == "front"


def test_expensas_need_a_number():
    text = "el valor de expensas mensuales, servicios y ABL | Expensas 229079"
    assert extract_attributes(text=text)[0]["expensas_ars"] == Decimal("229079")
