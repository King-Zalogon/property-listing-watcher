"""Argentine surface / room formats seen in real listings (offline, no network)."""
from decimal import Decimal

import pytest

from watcher.normalize import parse_m2, parse_rooms
from watcher.platforms.attributes import _from_text, parse_rooms_from_text


@pytest.mark.parametrize("text, expected", [
    ("65 m²", "65"),
    ("65m2", "65"),
    ("65 mts2", "65"),
    ("65 mts.", "65"),
    ("65,5 m²", "65.5"),
    ("47.46 m2", "47.46"),
    ("mts. 6.00", "6.00"),
    ("1.200,50 m²", "1200.50"),
    # dot as thousands separator
    ("1.200 m²", "1200"),
    ("1.200 mts2", "1200"),
    ("12.345.678 m2", "12345678"),
])
def test_parse_m2_formats(text, expected):
    assert parse_m2(text) == Decimal(expected)


@pytest.mark.parametrize("text", [
    "65 - 80 m²",
    "65 a 80 m2",
    "80 m² a 120 m²",
    "Sup. total 80 / cubierta 65",
    "80 m2 / 65 m2",
    "s/d",
    "-",
])
def test_parse_m2_ambiguous_is_none(text):
    assert parse_m2(text) is None


@pytest.mark.parametrize("text, expected", [
    ("2", 2),
    ("monoambiente", 1),
    ("Mono ambiente", 1),
    ("2 amb.", 2),
    ("2 Amb", 2),
    ("3 ambientes", 3),
    ("4 amb", 4),
    ("PH 3 amb", 3),
])
def test_parse_rooms_labels(text, expected):
    assert parse_rooms(text) == expected


@pytest.mark.parametrize("text", [
    "2 dormitorios",
    "2 o 3 ambientes",
    "2 a 3 amb",
    "$ 60.000",
    "Este",
])
def test_parse_rooms_ambiguous_or_not_ambientes_is_none(text):
    assert parse_rooms(text) is None


@pytest.mark.parametrize("text, expected", [
    ("monoambiente", 1),
    ("Mono ambiente a estrenar", 1),
    ("PH 3 amb", 3),
    ("3 amb.", 3),
    ("2 ambientes 1 dormitorio", 2),
    ("1 dormitorio, 3 ambientes", 3),
    ("2 dormitorios", 2),  # existing model semantics
])
def test_parse_rooms_from_text(text, expected):
    assert parse_rooms_from_text(text) == expected


@pytest.mark.parametrize("text", ["2 o 3 ambientes", "2 a 3 amb", "2 - 3 ambientes"])
def test_parse_rooms_from_text_range_is_none(text):
    assert parse_rooms_from_text(text) is None


def test_text_attributes_surfaces():
    r = _from_text("Sup. total 80 / cubierta 65")
    assert (r["total_m2"], r["covered_m2"]) == (Decimal("80"), Decimal("65"))
    r = _from_text("Superficie total: 1.200 m2")
    assert r["total_m2"] == Decimal("1200")
    r = _from_text("Sup. total: 80 m² Sup. cubierta: 65 m²")
    assert (r["total_m2"], r["covered_m2"]) == (Decimal("80"), Decimal("65"))
