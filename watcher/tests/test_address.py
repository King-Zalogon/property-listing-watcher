"""Cross-platform address_block_key normalization, using real address strings
emitted by the three platforms."""
import pytest

from watcher.normalize import address_block_key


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
