"""Cross-site duplicate detection (now meaningful with two sites)."""
from decimal import Decimal

import pytest

from watcher.models import (
    Currency,
    DuplicateFlag,
    Listing,
    Observation,
    Operation,
    Platform,
    Site,
)
from watcher.services.dedup import (
    find_duplicate_candidates,
    reject_stale_pending_flags,
)


@pytest.fixture
def two_sites(db):
    hakim = Site.objects.create(name="Hakim", base_url="https://h", platform=Platform.TOKKO)
    mandia = Site.objects.create(name="Mandia", base_url="https://m", platform=Platform.PIXEL)
    return hakim, mandia


def _listing(site, pid, *, addr="Av San Martin 4978", ptype="Departamento", agency=""):
    return Listing.objects.create(
        site=site, publication_id=pid, canonical_url=f"{site.base_url}/{pid}",
        operation_type=Operation.SALE, property_type=ptype,
        neighborhood="Villa Urquiza", address_block=addr, source_agency=agency or site.name,
    )


def _obs(listing, *, price, m2, kind="total", rooms=3):
    Observation.objects.create(
        listing=listing, native_price=Decimal(price), native_currency=Currency.USD,
        total_m2=Decimal(m2), surface_kind=kind, rooms=rooms,
    )


def test_same_property_across_sites_flagged_once(two_sites):
    hakim, mandia = two_sites
    a = _listing(hakim, "1", agency="Hakim")
    _obs(a, price="80000", m2="47")
    b = _listing(mandia, "2", agency="Otra Inmobiliaria")  # different agency
    _obs(b, price="85000", m2="48")  # different price, within m2 tolerance
    created = find_duplicate_candidates()
    assert len(created) == 1
    flags = DuplicateFlag.objects.all()
    assert flags.count() == 1
    assert flags.first().status == DuplicateFlag.Status.PENDING


def test_idempotent_no_duplicate_flags(two_sites):
    hakim, mandia = two_sites
    _obs(_listing(hakim, "1"), price="80000", m2="47")
    _obs(_listing(mandia, "2"), price="85000", m2="48")
    find_duplicate_candidates()
    find_duplicate_candidates()  # second pass must not create a second flag
    assert DuplicateFlag.objects.count() == 1


def test_distinct_properties_not_flagged(two_sites):
    hakim, mandia = two_sites
    _obs(_listing(hakim, "1", addr="Calle A 100"), price="80000", m2="47")
    _obs(_listing(mandia, "2", addr="Calle B 900"), price="80000", m2="47")
    find_duplicate_candidates()
    assert DuplicateFlag.objects.count() == 0


def test_mismatched_surface_basis_not_flagged(two_sites):
    # Same address/size but one is "total" and the other "covered" -> not comparable.
    hakim, mandia = two_sites
    _obs(_listing(hakim, "1"), price="80000", m2="47", kind="total")
    _obs(_listing(mandia, "2"), price="80000", m2="47", kind="covered")
    find_duplicate_candidates()
    assert DuplicateFlag.objects.count() == 0


def test_same_site_pair_not_flagged(two_sites):
    hakim, _ = two_sites
    _obs(_listing(hakim, "1"), price="80000", m2="47")
    _obs(_listing(hakim, "2"), price="80000", m2="47")
    find_duplicate_candidates()
    assert DuplicateFlag.objects.count() == 0


# --- Prompt #21: false-positive regressions ---------------------------------

def test_flag1_date_streets_do_not_match(two_sites):
    # italsud "25 de Mayo al 700" (Retiro) vs tovado "11 de Septiembre 2800"
    # (Núñez): both were keyed "0" by the old normalizer and matched on type +
    # m²(43 vs 45, within tol) + rooms. Different streets -> no flag now.
    italsud, tovado = two_sites
    _obs(_listing(italsud, "1", addr="25 de Mayo al 700"), price="69500", m2="43", rooms=2)
    _obs(_listing(tovado, "2", addr="11 de Septiembre 2800"), price="120000", m2="45", rooms=2)
    find_duplicate_candidates()
    assert DuplicateFlag.objects.count() == 0


def test_flag2_streetnumber_vs_intersection_do_not_match(two_sites):
    # pizzino "25 de Mayo al 700" (Retiro) vs tovado "3 de Febrero y Blanco
    # Encalada" (Belgrano, intersection): both keyed "0" before; now the
    # intersection is uncomparable ("") and the street-number key differs.
    pizzino, tovado = two_sites
    _obs(_listing(pizzino, "1", addr="25 de Mayo al 700"), price="79000", m2="50", rooms=2)
    _obs(_listing(tovado, "2", addr="3 de Febrero y Blanco Encalada"), price="194000", m2="50", rooms=2)
    find_duplicate_candidates()
    assert DuplicateFlag.objects.count() == 0


def test_different_intersections_never_flag(two_sites):
    # Two genuinely different corners, same type/size -> both keys empty
    # ("cannot compare") -> no flag (they must not collide with each other).
    a, b = two_sites
    _obs(_listing(a, "1", addr="3 de Febrero y Blanco Encalada"), price="150000", m2="50")
    _obs(_listing(b, "2", addr="Cabildo y Juramento"), price="150000", m2="50")
    find_duplicate_candidates()
    assert DuplicateFlag.objects.count() == 0


def test_degenerate_stored_key_never_matches(two_sites):
    # Even if a stale legacy "0" key is persisted (pre-#21 rows not yet
    # backfilled), the dedup guard must decline it on either side.
    a, b = two_sites
    la = _listing(a, "1", addr="25 de Mayo al 700"); _obs(la, price="80000", m2="47")
    lb = _listing(b, "2", addr="11 de Septiembre 2800"); _obs(lb, price="80000", m2="47")
    Listing.objects.filter(pk__in=[la.pk, lb.pk]).update(address_block_key="0")
    find_duplicate_candidates()
    assert DuplicateFlag.objects.count() == 0


def test_genuine_duplicate_still_fires_after_fix(two_sites):
    # Guard against over-correction: a real same-property cross-site pair with a
    # normal street address must still flag.
    a, b = two_sites
    _obs(_listing(a, "1", addr="Av. San Martin 4978", agency="A"), price="80000", m2="47")
    _obs(_listing(b, "2", addr="San Martín 4978", agency="B"), price="85000", m2="48")
    created = find_duplicate_candidates()
    assert len(created) == 1


# --- Prompt #21 Part D: retiring stale bug-flags ----------------------------

def test_reject_stale_pending_flags_resolves_false_positive(two_sites):
    # A pending flag whose listings no longer look like duplicates (their keys
    # were fixed) is auto-rejected; a genuine one is left pending for review.
    a, b = two_sites
    # Stale pair (date streets): create the flag directly, as the old buggy pass
    # would have, then confirm the recheck rejects it.
    sa = _listing(a, "1", addr="25 de Mayo al 700"); _obs(sa, price="69500", m2="43", rooms=2)
    sb = _listing(b, "2", addr="11 de Septiembre 2800"); _obs(sb, price="120000", m2="45", rooms=2)
    stale = DuplicateFlag.objects.create(
        listing_a=sa, listing_b=sb, match_reason="legacy 0-key match",
        status=DuplicateFlag.Status.PENDING,
    )
    # Genuine pair (same street) -> must remain pending.
    ga = _listing(a, "3", addr="Av. San Martin 4978"); _obs(ga, price="80000", m2="47")
    gb = _listing(b, "4", addr="San Martín 4978"); _obs(gb, price="85000", m2="48")
    genuine = DuplicateFlag.objects.create(
        listing_a=ga, listing_b=gb, match_reason="same block",
        status=DuplicateFlag.Status.PENDING,
    )

    rejected = reject_stale_pending_flags()

    assert [f.pk for f in rejected] == [stale.pk]
    stale.refresh_from_db(); genuine.refresh_from_db()
    assert stale.status == DuplicateFlag.Status.REJECTED
    assert stale.user_decision_at is not None
    assert genuine.status == DuplicateFlag.Status.PENDING


# --- Issue #43: comma-inverted streets / number-less keys -------------------

def test_flag13_inverted_vega_two_blocks_apart_not_flagged(two_sites):
    # figueroahermida "Vega al 5800" (39 m² covered) vs luisio "Vega al 5600"
    # (40 m² covered): both keyed "vega" before the fix.
    a, b = two_sites
    _obs(_listing(a, "1", addr="VEGA, NICETO, CNEL. al 5800 1º"), price="90000", m2="39", kind="covered", rooms=2)
    _obs(_listing(b, "2", addr="VEGA, NICETO, CNEL. al 5600 4º B"), price="95000", m2="40", kind="covered", rooms=2)
    find_duplicate_candidates()
    assert DuplicateFlag.objects.count() == 0


def test_inverted_street_same_block_still_flagged(two_sites):
    # Human-in-the-loop preserved: the same block on both sides is still flagged.
    a, b = two_sites
    _obs(_listing(a, "1", addr="VEGA, NICETO, CNEL. al 5800 1º"), price="90000", m2="39", kind="covered", rooms=2)
    _obs(_listing(b, "2", addr="Vega, Niceto, Cnel. 5820"), price="95000", m2="40", kind="covered", rooms=2)
    created = find_duplicate_candidates()
    assert len(created) == 1
    assert DuplicateFlag.objects.get().status == DuplicateFlag.Status.PENDING


@pytest.mark.parametrize("addr", ["Vega", "25 de Mayo", "Av. Cabildo"])
def test_numberless_key_never_anchors_a_duplicate(two_sites, addr):
    a, b = two_sites
    _obs(_listing(a, "1", addr=addr), price="80000", m2="47")
    _obs(_listing(b, "2", addr=addr), price="80000", m2="47")
    find_duplicate_candidates()
    assert DuplicateFlag.objects.count() == 0


def test_stale_numberless_stored_key_never_matches(two_sites):
    # Rows keyed "vega" by the old normalizer and not yet re-keyed.
    a, b = two_sites
    la = _listing(a, "1", addr="VEGA, NICETO, CNEL. al 5800 1º"); _obs(la, price="90000", m2="39")
    lb = _listing(b, "2", addr="VEGA, NICETO, CNEL. al 5600 4º B"); _obs(lb, price="95000", m2="40")
    Listing.objects.filter(pk__in=[la.pk, lb.pk]).update(address_block_key="vega")
    find_duplicate_candidates()
    assert DuplicateFlag.objects.count() == 0


def test_reject_stale_pending_flags_clears_flag13(two_sites):
    a, b = two_sites
    la = _listing(a, "1", addr="VEGA, NICETO, CNEL. al 5800 1º"); _obs(la, price="90000", m2="39", kind="covered")
    lb = _listing(b, "2", addr="VEGA, NICETO, CNEL. al 5600 4º B"); _obs(lb, price="95000", m2="40", kind="covered")
    Listing.objects.filter(pk__in=[la.pk, lb.pk]).update(address_block_key="vega")
    flag = DuplicateFlag.objects.create(
        listing_a=la, listing_b=lb, match_reason="same block (vega)",
        status=DuplicateFlag.Status.PENDING,
    )
    assert [f.pk for f in reject_stale_pending_flags()] == [flag.pk]
    flag.refresh_from_db()
    assert flag.status == DuplicateFlag.Status.REJECTED


# --- Issue #44: exact, differing house numbers are different properties -----

def _pair(two_sites, addr_a, addr_b, *, m2_a="67.88", m2_b="66"):
    a, b = two_sites
    _obs(_listing(a, "1", addr=addr_a), price="100000", m2=m2_a)
    _obs(_listing(b, "2", addr=addr_b), price="100000", m2=m2_b)
    find_duplicate_candidates()
    return DuplicateFlag.objects.all()


def test_flag16_exact_different_numbers_not_flagged(two_sites):
    # Hakim "Victorica al 3136 PB C" vs dlaurenzano "Victorica 3140": both key
    # "victorica 3100", but 3136 and 3140 are different buildings.
    assert _pair(two_sites, "Victorica al 3136 PB C", "Victorica 3140").count() == 0


def test_round_number_side_still_flagged(two_sites):
    # "5600" is a block approximation, so the block-level comparison applies.
    assert _pair(two_sites, "Monroe al 5600", "Monroe 5634", m2_a="60", m2_b="61").count() == 1


def test_same_exact_number_with_unit_still_flagged(two_sites):
    assert _pair(two_sites, "Mendoza 5235 2°13", "Mendoza 5235", m2_a="60", m2_b="61").count() == 1


def test_reject_stale_pending_flags_clears_exact_different_pair(two_sites):
    a, b = two_sites
    la = _listing(a, "1", addr="Victorica al 3136 PB C"); _obs(la, price="1", m2="67.88")
    lb = _listing(b, "2", addr="Victorica 3140"); _obs(lb, price="1", m2="66")
    flag = DuplicateFlag.objects.create(
        listing_a=la, listing_b=lb, match_reason="block match",
        status=DuplicateFlag.Status.PENDING,
    )
    assert [f.pk for f in reject_stale_pending_flags()] == [flag.pk]
    flag.refresh_from_db()
    assert flag.status == DuplicateFlag.Status.REJECTED


# --- Issue #65: a trailing "<month> de <year>" is not a house-number block ----

@pytest.mark.parametrize("key,expected", [
    ("25 de mayo 700", True),                       # block after a date-named street
    ("15 de noviembre de 1889 2300", True),
    ("giribone 2300", True),
    ("monroe 1889", True),                          # a bare 4-digit number is a real block
    ("15 de noviembre de 1889", False),             # the year is part of the name
    ("11 de septiembre de 1888", False),
    ("9 de julio", False),
    ("vega", False),
    ("", False),
])
def test_key_has_house_number_block(key, expected):
    from watcher.normalize import key_has_house_number_block
    assert key_has_house_number_block(key) is expected


def test_numberless_year_street_never_anchors_a_duplicate(two_sites):
    a, b = two_sites
    _obs(_listing(a, "1", addr="15 de Noviembre de 1889"), price="80000", m2="47")
    _obs(_listing(b, "2", addr="15 de Noviembre de 1889"), price="80000", m2="47")
    find_duplicate_candidates()
    assert DuplicateFlag.objects.count() == 0


def test_stale_pre_fix_year_key_never_matches(two_sites):
    # Rows keyed '15 de noviembre de 1800' by the pre-#25 normalizer, not yet re-keyed.
    a, b = two_sites
    la = _listing(a, "1", addr="15 de Noviembre de 1889"); _obs(la, price="1", m2="47")
    lb = _listing(b, "2", addr="15 de Noviembre de 1889"); _obs(lb, price="1", m2="47")
    Listing.objects.filter(pk__in=[la.pk, lb.pk]).update(address_block_key="15 de noviembre de 1800")
    find_duplicate_candidates()
    assert DuplicateFlag.objects.count() == 0


def test_year_street_two_exact_different_numbers_not_flagged(two_sites):
    # Unchanged by #65: 2345 vs 2350 are two exact, different doors (#44).
    flags = _pair(two_sites, "15 de Noviembre de 1889 2345", "15 de Noviembre de 1889 2350",
                  m2_a="60", m2_b="61")
    assert flags.count() == 0


def test_year_street_round_block_vs_exact_number_still_flagged(two_sites):
    # Unchanged by #65: a round "2300" is a block approximation, so the block match applies.
    flags = _pair(two_sites, "15 de Noviembre de 1889 2300", "15 de Noviembre de 1889 2345",
                  m2_a="60", m2_b="61")
    assert flags.count() == 1


def test_reject_stale_pending_flags_clears_numberless_year_pair(two_sites):
    a, b = two_sites
    la = _listing(a, "1", addr="15 de Noviembre de 1889"); _obs(la, price="1", m2="47")
    lb = _listing(b, "2", addr="15 de Noviembre de 1889"); _obs(lb, price="1", m2="47")
    flag = DuplicateFlag.objects.create(
        listing_a=la, listing_b=lb, match_reason="same block (key ended in the year)",
        status=DuplicateFlag.Status.PENDING,
    )
    assert [f.pk for f in reject_stale_pending_flags()] == [flag.pk]
    flag.refresh_from_db()
    assert flag.status == DuplicateFlag.Status.REJECTED
