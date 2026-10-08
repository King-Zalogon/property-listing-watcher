"""Generated input contracts for pure listing normalizers and attribute parsers."""
from decimal import Decimal
from types import SimpleNamespace

from hypothesis import given, settings
from hypothesis import strategies as st

from watcher.normalize import (
    address_block_key,
    exact_house_number,
    key_has_house_block,
    normalize_neighborhood,
    normalize_operation,
    parse_m2,
    parse_price,
    parse_rooms,
)
from watcher.platforms.attributes import (
    AMENITIES,
    extract_attributes,
    parse_floor,
    parse_rooms_from_text,
    photo_candidate,
)


@given(st.integers(min_value=0, max_value=999_999), st.integers(min_value=0, max_value=99))
def test_parse_m2_round_trips_decimal_dot_and_comma(whole, cents):
    expected = Decimal(f"{whole}.{cents:02d}")
    assert parse_m2(f"{whole}.{cents:02d} m²") == expected
    assert parse_m2(f"superficie {whole},{cents:02d} m2") == expected


@given(st.integers(min_value=0, max_value=100_000))
def test_parse_rooms_accepts_only_plain_integer_counts(rooms):
    assert parse_rooms(str(rooms)) == rooms
    assert parse_rooms(f"  {rooms}  ") == rooms
    assert parse_rooms(f"{rooms} expensas") is None


@given(st.sampled_from(["venta", "ventas", "alquiler", "alquileres", "alquiler temporario"]))
def test_operation_normalization_is_case_and_whitespace_insensitive(operation):
    expected = normalize_operation(operation)
    assert expected
    assert normalize_operation(f"  {operation.upper()}  ") == expected
    assert normalize_operation(operation) == expected


@given(st.sampled_from(["Villa Urquiza", "urquiza r", "Urquiza R"]))
def test_neighborhood_alias_normalization_is_idempotent(alias):
    canonical = normalize_neighborhood(alias)
    assert canonical == "Villa Urquiza"
    assert normalize_neighborhood(canonical) == canonical


@given(
    st.sampled_from(["Giribone", "Mendoza", "San Martin", "Constitución", "Azcuenaga"]),
    st.integers(min_value=1, max_value=99_999),
)
def test_generated_street_numbers_produce_consistent_address_keys(street, number):
    raw = f"{street} {number}"
    key = address_block_key(raw)
    assert key == address_block_key(f"Av. {street} {number}")
    assert key_has_house_block(key)
    if number % 100:
        assert exact_house_number(raw) == number
    else:
        assert exact_house_number(raw) is None


@settings(deadline=None)
@given(st.text(max_size=120))
def test_arbitrary_address_text_is_safe_and_deterministic(raw):
    assert address_block_key(raw) == address_block_key(raw)
    assert exact_house_number(raw) == exact_house_number(raw)
    assert isinstance(key_has_house_block(raw), bool)
    neighborhood = normalize_neighborhood(raw)
    assert isinstance(neighborhood, str)
    assert normalize_neighborhood(neighborhood) == neighborhood
    assert normalize_operation(raw) in {"", "sale", "rent"}


@settings(deadline=None)
@given(st.integers(min_value=1, max_value=30), st.sampled_from([
    "amb", "ambiente", "ambientes", "dormitorio", "dormitorios", "habitación", "habitaciones",
]))
def test_room_text_parser_accepts_explicit_supported_units(rooms, unit):
    assert parse_rooms_from_text(f"{rooms} {unit}") == rooms


@given(st.integers(min_value=1, max_value=99), st.sampled_from(["", "er", "do", "to", "ro", "°", "º"]))
def test_floor_parser_normalizes_numeric_ordinal_suffixes(floor, suffix):
    assert parse_floor(f"{floor}{suffix} piso") == str(floor)
    assert parse_floor(f"{floor}{suffix} subsuelo") == f"SS{floor}"


@settings(deadline=None)
@given(st.booleans())
def test_structured_boolean_attributes_preserve_both_values(value):
    parsed, sources = extract_attributes(structured={"garage": value})
    assert parsed["garage"] is value
    assert sources["garage"] == "structured"


@settings(deadline=None)
@given(st.sampled_from(sorted(AMENITIES)))
def test_structured_amenities_accept_their_canonical_vocabulary(amenity):
    parsed, sources = extract_attributes(structured={"amenities": [amenity]})
    assert parsed["amenities"] == [amenity]
    assert sources["amenities"] == "structured"


@given(st.integers(min_value=1, max_value=99_999), st.integers(min_value=0, max_value=99))
def test_structured_surface_extraction_preserves_positive_decimal_values(whole, cents):
    expected = Decimal(f"{whole}.{cents:02d}")
    parsed, _ = extract_attributes(structured={"total_m2": f"{whole}.{cents:02d} m²"})
    assert parsed["total_m2"] == expected


@given(st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=1, max_size=40))
def test_photo_candidate_reads_lazy_asset_urls(path):
    expected = f"https://agency.example/{path}.webp"
    image = SimpleNamespace(attributes={"data-src": expected, "src": "fallback.jpg"})
    assert photo_candidate(image) == expected


def test_photo_candidate_rejects_icons_and_inline_data():
    for value in ("icon.svg", "/prop-icons/garage.png", "photo-video-360.webp", "data:image/png;base64,AAAA"):
        image = SimpleNamespace(attributes={"src": value})
        assert photo_candidate(image) == ""


def test_generated_failures_have_explicit_regression_examples():
    assert parse_floor("3º piso") == "3"
    assert parse_floor("3º subsuelo") == "SS3"
    assert parse_rooms_from_text("1 habitación") == 1
    parsed, _ = extract_attributes(structured={"amenities": ["air_conditioning", "elevator"]})
    assert parsed["amenities"] == ["air_conditioning", "elevator"]


@settings(deadline=None)
@given(st.text(alphabet="xyz 123", max_size=80))
def test_unrecognized_text_is_deterministic_and_not_returned_verbatim(text):
    first = extract_attributes(text=text)
    second = extract_attributes(text=text)
    assert first == second
    values, sources = first
    assert set(values) == set(sources)
    assert all(value != text for value in values.values())


@settings(deadline=None)
@given(st.text(max_size=120))
def test_malformed_text_does_not_raise_or_change_parser_return_types(text):
    price, currency = parse_price(text)
    assert price is None or isinstance(price, Decimal)
    assert currency in {"", "ARS", "USD"}
    assert parse_m2(text) is None or isinstance(parse_m2(text), Decimal)
    assert parse_rooms(text) is None or isinstance(parse_rooms(text), int)
    assert isinstance(parse_floor(text), str)
    assert parse_rooms_from_text(text) is None or isinstance(parse_rooms_from_text(text), int)
    values, sources = extract_attributes(text=text)
    assert isinstance(values, dict)
    assert isinstance(sources, dict)
