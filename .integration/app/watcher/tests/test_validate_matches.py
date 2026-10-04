"""validate_matches: ad-hoc overrides, exclusion tally, and read-only guarantee."""
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command

from watcher.models import (
    Currency,
    Listing,
    Observation,
    Operation,
    Platform,
    SearchCriteria,
    Site,
)


@pytest.fixture
def world(db):
    crit = SearchCriteria.objects.create(
        name="v1", enabled=True, neighborhoods=["Villa Urquiza"],
        operation_type=Operation.SALE, price_currency=Currency.USD,
        price_min=45000, price_max=80000, m2_min=35,
    )
    site = Site.objects.create(name="Hakim", base_url="https://h", platform=Platform.TOKKO)

    def mk(pid, price, m2=50):
        l = Listing.objects.create(
            site=site, publication_id=pid, canonical_url=f"https://h/{pid}",
            operation_type=Operation.SALE, property_type="Departamento",
            neighborhood="Villa Urquiza", address_block="Giribone 2300",
        )
        Observation.objects.create(
            listing=l, native_price=Decimal(price), native_currency=Currency.USD,
            total_m2=Decimal(m2), surface_kind="total", rooms=2,
        )
        return l

    mk("in", 60000)       # within band -> matches default
    mk("over", 150000)    # above cap -> excluded by default
    return crit


def test_default_excludes_over_cap(world):
    out = StringIO()
    call_command("validate_matches", stdout=out)
    text = out.getvalue()
    assert "1 match(es)" in text
    assert "price_cap: 1" in text


def test_output_includes_cost_per_m2(world):
    out = StringIO()
    call_command("validate_matches", stdout=out)
    text = out.getvalue()
    # "in" listing: USD 60000 / 50 m2 = 1200.00/m2 total
    assert "USD 1200/m² total" in text


def test_no_max_price_surfaces_over_cap(world):
    out = StringIO()
    call_command("validate_matches", "--neighborhood", "Villa Urquiza", "--no-max-price", stdout=out)
    text = out.getvalue()
    assert "2 match(es)" in text
    assert "https://h/over" in text  # the >80k listing now shows, with its link


def test_read_only_does_not_change_stored_criteria(world):
    call_command("validate_matches", "--no-max-price", "--price-min", "1000", stdout=StringIO())
    stored = SearchCriteria.objects.get(pk=world.pk)
    assert stored.price_max == 80000  # unchanged
    assert stored.price_min == 45000


def test_output_includes_first_seen_and_days(world):
    out = StringIO()
    call_command("validate_matches", stdout=out)
    text = out.getvalue()
    # first_seen defaults to now for freshly-created listings -> "today".
    assert "first seen" in text
    assert "(today)" in text


def test_seen_marker_reflects_state(world):
    unseen = StringIO()
    call_command("validate_matches", stdout=unseen)
    assert "[ ]" in unseen.getvalue()          # default: not seen

    Listing.objects.filter(publication_id="in").update(seen=True)
    seen = StringIO()
    call_command("validate_matches", stdout=seen)
    assert "[seen]" in seen.getvalue()         # marker flips
