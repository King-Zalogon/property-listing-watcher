"""Cross-platform address_block_key normalization, using real address strings
emitted by the three platforms."""
import pytest

from watcher.normalize import address_block_key, exact_house_number


@pytest.mark.parametrize("raw,expected", [
    # Tokko forms ("... al NNNN", plain "Street NNNN")
    ("Pedro Ignacio Rivera al 5800", "pedro ignacio rivera 5800"),
    ("Giribone 2397", "giribone 2300"),
    ("Av. La Plata  al 1800", "la plata 1800"),
    # Pixel forms (street-type prefix, trailing postcode/city after a comma)
    ("Av. San Martin 4978", "san martin 4900"),
    ("Bolivia 4333, C1419DTQ Cdad. Autónoma de Buenos Aires, Argentina", "bolivia 4300"),
    # accents + casing fold
    ("Av. Córdoba 2350", "cordoba 2300"),
    ("", ""),
])
def test_address_block_key(raw, expected):
    assert address_block_key(raw) == expected


def test_street_type_prefix_collapses_across_sources():
    # Same street, one source includes "Av.", the other doesn't -> same key.
    assert address_block_key("Giribone 2397") == address_block_key("Av. Giribone 2310")


def test_block_rounding_groups_nearby_numbers():
    assert address_block_key("San Martin 4978") == address_block_key("San Martín 4955")
    assert address_block_key("San Martin 4978") != address_block_key("San Martin 4500")


# --- adversarial: only KNOWN leading street-type tokens are dropped ---------

def test_non_street_type_first_word_is_preserved():
    # "San" is not a street-type token -> must NOT be dropped.
    assert address_block_key("San Martín 1234") == "san martin 1200"
    assert address_block_key("San Martín 1234") == address_block_key("Av. San Martín 1234")


def test_honorific_leading_token_dropped():
    assert address_block_key("Dr. Rómulo Naón 2540") == "romulo naon 2500"
    # consistent whether or not the honorific is present
    assert address_block_key("Dr. Rómulo Naón 2540") == address_block_key("Rómulo Naón 2599")


def test_giribone_equivalence_block_rounded():
    assert address_block_key("Giribone 2397") == address_block_key("Av. Giribone 2300")


def test_street_named_like_nothing_is_dropped_wrongly():
    # A street that merely starts with a non-listed word stays intact.
    assert address_block_key("Bolivia 4333, C1419DTQ CABA") == "bolivia 4300"


# --- Prompt #21: date-named streets & intersections -------------------------

@pytest.mark.parametrize("raw,expected", [
    # Date-named streets begin with a number; the leading day is part of the
    # street name, and the number that FOLLOWS it is the house number. The old
    # "first digit" rule collapsed all of these to a degenerate "0".
    ("25 de Mayo al 700", "25 de mayo 700"),
    ("11 de Septiembre 2800", "11 de septiembre 2800"),
    ("3 DE FEBRERO al 2800", "3 de febrero 2800"),
    ("11 de Septiembre 1500", "11 de septiembre 1500"),
    # Floor/apt suffix after the house number is discarded.
    ("11 de Septiembre 2919 4º A", "11 de septiembre 2900"),
    # "Entre" cross-street context is dropped before parsing.
    ("9 de Julio 3900, E/ S. del Estero y Santa Fé", "9 de julio 3900"),
])
def test_date_named_streets_use_the_house_number(raw, expected):
    assert address_block_key(raw) == expected


def test_no_two_date_streets_share_a_key():
    # The exact Flag #1 pair: different date streets must NOT collapse together.
    assert address_block_key("25 de Mayo al 700") != address_block_key("11 de Septiembre 2800")


@pytest.mark.parametrize("raw", [
    "3 de Febrero y Blanco Encalada",  # Flag #2's tovado side
    "82 y Costanera al 100",
    "Calle 19 e/22 y 20",
    "15 al 200",                        # number-only, no street name
])
def test_intersection_and_streetless_addresses_are_uncomparable(raw):
    # No single house number / no real street name -> "cannot compare" (empty),
    # never a degenerate value that could equal another.
    assert address_block_key(raw) == ""


def test_different_intersections_do_not_collide():
    # Both reduce to "" (uncomparable); empties never anchor a dedup match, so
    # two different corners cannot be mistaken for the same property.
    a = address_block_key("3 de Febrero y Blanco Encalada")
    b = address_block_key("Cabildo y Juramento")
    assert a == "" and b == ""


# --- Issue #43: comma-inverted street names ---------------------------------

@pytest.mark.parametrize("raw,expected", [
    # "SURNAME, NAME, TITLE. al NNNN": the house number is after the commas.
    ("VEGA, NICETO, CNEL. al 5800 1º", "vega niceto cnel 5800"),
    ("VEGA, NICETO, CNEL. al 5600 4º B", "vega niceto cnel 5600"),
    ("Vega, Niceto 5634", "vega niceto 5600"),
    # A first part without a house number still re-joins its number.
    ("25 de Mayo, 700", "25 de mayo 700"),
    # A trailing locality/postcode is still cut, never re-joined.
    ("Vega, C1414 CABA", "vega"),
    ("Bolivia 4333, C1419DTQ CABA", "bolivia 4300"),
])
def test_comma_inverted_street_keeps_house_number(raw, expected):
    assert address_block_key(raw) == expected


def test_inverted_vega_addresses_two_blocks_apart_differ():
    # Flag #13: figueroahermida (al 5800) vs luisio (al 5600).
    assert (address_block_key("VEGA, NICETO, CNEL. al 5800 1º")
            != address_block_key("VEGA, NICETO, CNEL. al 5600 4º B"))


def test_cross_street_comma_clause_still_dropped():
    assert address_block_key("9 de Julio 3900, E/ S. del Estero y Santa Fé") == "9 de julio 3900"


# --- Issue #44: exact house numbers -----------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("Victorica al 3136 PB C", 3136),
    ("Victorica 3140", 3140),
    ("Mendoza 5235 2°13", 5235),           # floor/unit is not the house number
    ("25 de Mayo al 715", 715),            # leading day is part of the street
    ("Monroe al 5600", None),              # round "00" = block approximation
    ("Victorica 3100", None),
    ("Vega", None),
    ("", None),
    ("Calle A y Calle B 100", None),       # intersection
    ("VEGA, NICETO, CNEL. al 5834 1º", 5834),   # inverted street (#43) still counts
    # A plain postcode/unit after a comma is not the house number.
    ("Monroe, Belgrano, 1428", None),
    ("Monroe, Belgrano, 3° piso", None),
    ("Bolivia 4333, C1419DTQ Cdad. Autónoma de Buenos Aires", 4333),
])
def test_exact_house_number(raw, expected):
    assert exact_house_number(raw) == expected


# --- Issue #25: a date-with-year street name ----------------------------------

@pytest.mark.parametrize("raw,key,exact", [
    ("15 de Noviembre de 1889 2400", "15 de noviembre de 1889 2400", None),
    ("15 de Noviembre de 1889 2345", "15 de noviembre de 1889 2300", 2345),
    ("15 de Noviembre de 1889 1250", "15 de noviembre de 1889 1200", 1250),
    ("11 de Septiembre de 1888 2219 4º A", "11 de septiembre de 1888 2200", 2219),
    ("25 de Mayo de 1810 al 715", "25 de mayo de 1810 700", 715),
    # No house number: the year stays in the (bare) street name, exact is None.
    ("15 de Noviembre de 1889", "15 de noviembre de 1889", None),
])
def test_year_in_street_name_is_not_the_house_number(raw, key, exact):
    assert address_block_key(raw) == key
    assert exact_house_number(raw) == exact


def test_year_street_blocks_do_not_collide():
    assert address_block_key("15 de Noviembre de 1889 2345") != address_block_key(
        "15 de Noviembre de 1889 1250")


@pytest.mark.parametrize("raw,key,exact", [
    ("Mendoza 5235", "mendoza 5200", 5235),
    ("Monroe 1889", "monroe 1800", 1889),            # 4-digit house number, no month
    ("Mayo 1889", "mayo 1800", 1889),                # a month word alone is not "<month> de"
    ("25 de Mayo 1889", "25 de mayo 1800", 1889),    # no "de" before the number
])
def test_four_digit_house_numbers_still_count(raw, key, exact):
    assert address_block_key(raw) == key
    assert exact_house_number(raw) == exact
