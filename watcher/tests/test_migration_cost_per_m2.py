"""Prompt #10b: the 0008 data migration backfills cost_per_m2 on pre-existing
Observation rows (created before the field existed) without touching rows
that can't be computed (null/zero price or m2).

Uses MigrationExecutor to actually run the historical migration graph against
real pre-migration-shaped model classes, per Django's documented pattern for
testing data migrations -- not just re-checking the live compute_cost_per_m2
helper, which the ingest-time tests already cover.
"""
from decimal import Decimal

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

APP = "watcher"
BEFORE = "0006_alter_duplicateflag_status_and_more"
AFTER = "0008_backfill_cost_per_m2"


@pytest.mark.django_db(transaction=True)
def test_backfill_fills_existing_rows_and_skips_uncomputable():
    executor = MigrationExecutor(connection)
    leaf = executor.loader.graph.leaf_nodes()  # restore here when done

    try:
        # 1. Roll schema back to before cost_per_m2 existed.
        executor.migrate([(APP, BEFORE)])
        executor = MigrationExecutor(connection)
        old_state = executor.loader.project_state((APP, BEFORE))
        OldSite = old_state.apps.get_model(APP, "Site")
        OldListing = old_state.apps.get_model(APP, "Listing")
        OldObservation = old_state.apps.get_model(APP, "Observation")

        site = OldSite.objects.create(name="t", base_url="https://x", platform="tokko")
        listing = OldListing.objects.create(
            site=site, publication_id="1", canonical_url="https://x/1",
            operation_type="sale", property_type="Departamento",
            neighborhood="Villa Urquiza", status="active",
        )
        # Computable: USD price + total_m2 -> should be backfilled.
        computable = OldObservation.objects.create(
            listing=listing, native_price=Decimal("65000"), native_currency="USD",
            total_m2=Decimal("48.87"),
        )
        # Not computable: no price at all -> stays null, no crash.
        no_price = OldObservation.objects.create(
            listing=listing, native_currency="USD", total_m2=Decimal("40"),
        )
        # Not computable: m2 is zero -> stays null, no ZeroDivisionError.
        zero_m2 = OldObservation.objects.create(
            listing=listing, native_price=Decimal("60000"), native_currency="USD",
            total_m2=Decimal("0"),
        )

        # 2. Migrate forward through the field-add + backfill.
        executor = MigrationExecutor(connection)
        executor.migrate([(APP, AFTER)])

        # 3. Check with the historical model at the migration's target state;
        # the live model may have fields added by migrations after this one.
        current_state = executor.loader.project_state((APP, AFTER))
        MigratedObservation = current_state.apps.get_model(APP, "Observation")

        assert MigratedObservation.objects.get(pk=computable.pk).cost_per_m2 == Decimal("1330.06")
        assert MigratedObservation.objects.get(pk=no_price.pk).cost_per_m2 is None
        assert MigratedObservation.objects.get(pk=zero_m2.pk).cost_per_m2 is None
    finally:
        # Always leave the test DB at the latest schema for the rest of the suite.
        executor = MigrationExecutor(connection)
        executor.migrate(leaf)
