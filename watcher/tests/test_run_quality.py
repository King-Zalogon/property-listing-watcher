"""Every normalized crawl item is checked before it reaches persistent listings."""
from decimal import Decimal

import pytest

from watcher.models import Currency, Operation
from watcher.platforms.base import ParsedListing
from watcher.services.run_quality import assess


def _listing(pid, **changes):
    values = dict(
        publication_id=pid,
        canonical_url=f"https://agency.example/{pid}",
        operation_type=Operation.SALE,
        property_type="Departamento",
        neighborhood="Villa Urquiza",
        address_block="",
        native_price=Decimal("65000"),
        native_currency=Currency.USD,
        covered_m2=None,
        total_m2=Decimal("50"),
        rooms=2,
        surface_kind="total",
    )
    values.update(changes)
    return ParsedListing(**values)


def test_empty_required_fields_fail_the_run_contract():
    report = assess([_listing("", property_type="")])

    assert report.verdict == "failed"
    assert report.accepted == []
    assert report.metrics["invalid_count"] == 1
    assert report.samples == ["<missing id> (missing publication_id, missing property_type)"]


def test_half_sized_complete_catalog_is_suspect_and_never_looks_like_a_clean_run():
    report = assess([_listing(str(i)) for i in range(20)], previous_success_count=40)

    assert report.verdict == "suspect"
    assert report.metrics["catalog_drop_rate"] == 0.5
    assert any("delisting skipped" in failure for failure in report.failures)


def test_duplicate_ids_fail_closed_and_only_one_copy_is_accepted():
    report = assess([_listing(str(i)) for i in range(8)] + [_listing("0"), _listing("1")])

    assert report.verdict == "failed"
    assert len(report.accepted) == 8
    assert report.metrics["duplicate_count"] == 2


def test_missing_optional_fields_are_reported_as_coverage_without_rejecting_the_listing():
    report = assess([_listing("1", native_price=None, native_currency="", neighborhood="", address_block="")])

    assert report.verdict == "ok"
    assert len(report.accepted) == 1
    assert report.metrics["price_coverage"] == 0
    assert report.metrics["location_coverage"] == 0


@pytest.mark.parametrize("field,value", [
    ("canonical_url", "javascript:alert(1)"),
    ("canonical_url", "https://user:pass@agency.example/1"),
    ("canonical_url", "https://[invalid/1"),
    ("operation_type", "lease"),
    ("native_price", Decimal("-1")),
    ("total_m2", Decimal("NaN")),
    ("rooms", -1),
    ("availability", "maybe"),
])
def test_invalid_normalized_values_are_dropped(field, value):
    report = assess([_listing("1", **{field: value})])

    assert report.verdict == "failed"
    assert report.accepted == []
    assert report.metrics["invalid_count"] == 1


def test_incomplete_empty_response_is_suspect_without_pausing_as_a_schema_failure():
    report = assess([], complete=False)

    assert report.verdict == "suspect"
    assert not any("catalog is empty" in failure for failure in report.failures)


def test_http_and_retry_rates_make_anotherwise_valid_catalog_suspect():
    report = assess(
        [_listing("1")], requests_attempted=4, http_errors=2, retries=2,
        max_http_error_rate=0.25, max_retry_rate=0.50,
    )

    assert report.verdict == "suspect"
    assert report.metrics["http_error_rate"] == 0.5
    assert report.metrics["retry_rate"] == 0.5


def test_first_duration_runs_are_recorded_without_a_median_verdict():
    report = assess(
        [_listing("1")], duration_seconds=90, duration_median=10,
        duration_baseline_count=4, min_duration_baseline=5,
    )

    assert report.verdict == "ok"
    assert report.metrics["duration_seconds"] == 90
    assert "duration_median_multiple" not in report.metrics


def test_duration_monitor_uses_median_of_enough_successful_runs():
    report = assess(
        [_listing("1")], duration_seconds=40, duration_median=10,
        duration_baseline_count=5, min_duration_baseline=5,
        max_duration_median_multiple=3,
    )

    assert report.verdict == "suspect"
    assert report.metrics["duration_median_multiple"] == 4


def test_duration_excludes_measured_policy_wait_but_retains_slow_server_signal():
    options = dict(duration_median=65.72, duration_baseline_count=5, planned_wait_seconds=770)
    report = assess([_listing("1")], duration_seconds=847, **options)
    assert report.verdict == "ok"
    assert report.metrics["duration_seconds"] == 847 and report.metrics["monitored_seconds"] == 77
    assert assess([_listing("1")], duration_seconds=1000, **options).verdict == "suspect"
