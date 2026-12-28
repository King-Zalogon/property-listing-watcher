"""Validate and monitor every parsed catalog before ingest (issue #222).

These checks are deliberately conservative. A few malformed cards or an abrupt
catalog shrink make a run suspect; a badly broken schema or many duplicate IDs
fail closed. Suspect runs may refresh valid observations, but cannot delist or
send match alerts. Failed runs write nothing. Metrics contain only the fields
already extracted by adapters, never descriptions, photos, or contact details.
"""
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

from ..models import Currency, Operation, SurfaceKind

SAMPLE_LIMIT = 5


@dataclass
class RunQuality:
    verdict: str = "ok"  # ok | suspect | failed
    accepted: list = field(default_factory=list)
    failures: list = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    samples: list = field(default_factory=list)


def _valid_listing(listing):
    """Return contract violations for one normalized ParsedListing."""
    errors = []
    publication_id = getattr(listing, "publication_id", None)
    url = getattr(listing, "canonical_url", None)
    operation = getattr(listing, "operation_type", None)
    property_type = getattr(listing, "property_type", None)

    if not isinstance(publication_id, str) or not publication_id.strip():
        errors.append("missing publication_id")
    if not isinstance(url, str):
        errors.append("missing canonical_url")
    else:
        try:
            parsed = urlsplit(url)
        except ValueError:
            parsed = None
        if (parsed is None or parsed.scheme not in ("http", "https") or not parsed.hostname
                or parsed.username is not None or parsed.password is not None):
            errors.append("invalid canonical_url")
    if operation not in Operation.values:
        errors.append("invalid operation_type")
    if not isinstance(property_type, str) or not property_type.strip():
        errors.append("missing property_type")

    currency = getattr(listing, "native_currency", "")
    price = getattr(listing, "native_price", None)
    if not isinstance(currency, str) or (currency and currency not in Currency.values):
        errors.append("invalid native_currency")
    if price is not None:
        if not isinstance(price, Decimal):
            errors.append("invalid native_price")
        elif not price.is_finite() or price <= 0:
            errors.append("invalid native_price")

    for field_name in ("covered_m2", "total_m2"):
        value = getattr(listing, field_name, None)
        if value is not None:
            if not isinstance(value, Decimal):
                errors.append(f"invalid {field_name}")
            else:
                # Several adapters use zero to mean "surface not published";
                # keep that historical representation but do not count it as coverage.
                if not value.is_finite() or value < 0:
                    errors.append(f"invalid {field_name}")

    rooms = getattr(listing, "rooms", None)
    if rooms is not None and (not isinstance(rooms, int) or isinstance(rooms, bool) or rooms < 0):
        errors.append("invalid rooms")
    if getattr(listing, "surface_kind", None) not in SurfaceKind.values:
        errors.append("invalid surface_kind")
    if getattr(listing, "availability", None) not in {"available", "reserved", "sold"}:
        errors.append("invalid availability")
    for field_name in ("neighborhood", "address_block", "source_agency"):
        if not isinstance(getattr(listing, field_name, ""), str):
            errors.append(f"invalid {field_name}")
    return errors


def assess(
    listings,
    *,
    previous_success_count=None,
    complete=True,
    max_invalid_rate=0.10,
    max_duplicate_rate=0.05,
    max_catalog_drop=0.30,
    min_baseline_for_drop=10,
    http_errors=0,
    requests_attempted=0,
    retries=0,
    duration_seconds=0,
    planned_wait_seconds=0,
    duration_median=None,
    duration_baseline_count=0,
    max_http_error_rate=0.25,
    max_retry_rate=0.50,
    max_duration_median_multiple=3.0,
    min_duration_baseline=5,
):
    """Validate items, calculate per-run coverage, and return an ``ok/suspect/failed`` verdict.

    The count-drop monitor is disabled for incomplete enumerations and catalogs
    smaller than ten rows, where a single legitimate change would be noisy.
    """
    rows = list(listings)
    report = RunQuality()
    failed = False
    count = len(rows)
    report.metrics["listing_count"] = count
    request_count = max(int(requests_attempted or 0), 0)
    error_count = max(int(http_errors or 0), 0)
    retry_count = max(int(retries or 0), 0)
    http_error_rate = error_count / request_count if request_count else 0.0
    retry_rate = retry_count / request_count if request_count else 0.0
    report.metrics.update({
        "http_errors": error_count,
        "http_error_rate": round(http_error_rate, 4),
        "retry_count": retry_count,
        "retry_rate": round(retry_rate, 4),
        "requests_attempted": request_count,
        "duration_seconds": round(max(float(duration_seconds or 0), 0.0), 2),
    })
    monitored = max(0.0, report.metrics["duration_seconds"] - planned_wait_seconds)
    report.metrics["monitored_seconds"] = round(monitored, 2)
    if duration_median is not None:
        baseline = float(duration_median)
        report.metrics["duration_median_seconds"] = round(baseline, 2)
        report.metrics["duration_baseline_count"] = int(duration_baseline_count)
        if duration_baseline_count >= min_duration_baseline and baseline > 0:
            duration_multiple = monitored / baseline
            report.metrics["duration_median_multiple"] = round(duration_multiple, 2)
            if duration_multiple > max_duration_median_multiple:
                report.failures.append(
                    f"run duration was {duration_multiple:.1f}x the median of successful runs "
                    f"(limit {max_duration_median_multiple:.1f}x)"
                )
    if request_count and http_error_rate > max_http_error_rate:
        report.failures.append(
            f"HTTP error rate {http_error_rate:.0%} exceeds {max_http_error_rate:.0%}"
        )
    if request_count and retry_rate > max_retry_rate:
        report.failures.append(
            f"retry rate {retry_rate:.0%} exceeds {max_retry_rate:.0%}"
        )

    invalid = []
    valid = []
    for row in rows:
        errors = _valid_listing(row)
        if errors:
            invalid.append((row, errors))
        else:
            valid.append(row)

    # Deduplicate before any writes; keep the first card for a publication ID.
    seen_ids = set()
    unique = []
    duplicate_ids = []
    for row in valid:
        if row.publication_id in seen_ids:
            duplicate_ids.append(row.publication_id)
            continue
        seen_ids.add(row.publication_id)
        unique.append(row)
    report.accepted = unique

    report.metrics.update({
        "valid_count": len(valid),
        "invalid_count": len(invalid),
        "invalid_rate": round(len(invalid) / count, 4) if count else 1.0,
        "duplicate_count": len(duplicate_ids),
        "duplicate_rate": round(len(duplicate_ids) / count, 4) if count else 0.0,
        "price_coverage": _coverage(unique, lambda r: r.native_price is not None and bool(r.native_currency)),
        "area_coverage": _coverage(unique, lambda r: _has_area(r.covered_m2) or _has_area(r.total_m2)),
        "location_coverage": _coverage(unique, lambda r: bool(r.neighborhood or r.address_block)),
        "type_coverage": _coverage(unique, lambda r: bool(r.property_type.strip())),
        # The same over every parsed row, valid or not (Issue #297): when the contract rejects them
        # all, the coverage above reads 0% for every field and can't say which one is missing.
        "parsed_coverage": {
            "price": _coverage(rows, lambda r: getattr(r, "native_price", None) is not None),
            "area": _coverage(rows, lambda r: _has_area(getattr(r, "covered_m2", None))
                              or _has_area(getattr(r, "total_m2", None))),
            "location": _coverage(rows, lambda r: bool(getattr(r, "neighborhood", None)
                                                      or getattr(r, "address_block", None))),
            "type": _coverage(rows, lambda r: isinstance(getattr(r, "property_type", None), str)
                              and bool(r.property_type.strip())),
        },
    })
    sample_ids = [
        f"{getattr(row, 'publication_id', '') or '<missing id>'} ({', '.join(errors)})"
        for row, errors in invalid
    ]
    sample_ids.extend(f"{pid} (duplicate publication_id)" for pid in duplicate_ids)
    report.samples = list(dict.fromkeys(sample_ids))[:SAMPLE_LIMIT]

    if not count and complete:
        report.failures.append("catalog is empty; refusing to publish or delist")
        failed = True
    elif not count:
        report.failures.append("incomplete enumeration returned no listing cards; delisting skipped")
    if count and len(invalid) / count > max_invalid_rate:
        report.failures.append(
            f"{len(invalid)}/{count} listings violate the normalized item contract "
            f"(limit {max_invalid_rate:.0%})"
        )
        failed = True
    elif invalid:
        report.failures.append(f"dropped {len(invalid)} listing(s) that violate the normalized item contract")

    duplicate_rate = len(duplicate_ids) / count if count else 0.0
    if duplicate_rate > max_duplicate_rate:
        report.failures.append(
            f"{len(duplicate_ids)}/{count} listing IDs are duplicates (limit {max_duplicate_rate:.0%})"
        )
        failed = True
    elif duplicate_ids:
        report.failures.append(f"dropped {len(duplicate_ids)} duplicate listing ID(s)")

    drop = None
    current_count = len(unique)
    if previous_success_count is not None and previous_success_count >= min_baseline_for_drop:
        drop = max(0.0, 1 - current_count / previous_success_count)
        report.metrics["catalog_drop_rate"] = round(drop, 4)
        if complete and drop > max_catalog_drop:
            report.failures.append(
                f"valid catalog count dropped {drop:.0%} from the previous successful run; delisting skipped"
            )

    if failed:
        report.verdict = "failed"
    elif report.failures:
        report.verdict = "suspect"
    return report


def _coverage(rows, predicate):
    return round(sum(bool(predicate(row)) for row in rows) / len(rows), 4) if rows else 0.0


def _has_area(value):
    try:
        return value is not None and Decimal(value).is_finite() and Decimal(value) > 0
    except (InvalidOperation, TypeError, ValueError):
        return False
