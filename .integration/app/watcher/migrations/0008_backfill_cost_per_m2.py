"""Backfill Observation.cost_per_m2 for rows created before Prompt #10b.

Data-preserving: only fills the new nullable field: rows where usd_price or
match_m2 is null/zero/negative are left null, exactly as compute_cost_per_m2
(watcher/normalize.py) would leave them at ingest time. The formula is
inlined rather than imported so this migration keeps working unchanged even
if the live helper is refactored later -- standard Django migration hygiene.
"""
from decimal import Decimal

from django.db import migrations


def _cost_per_m2(usd_price, m2):
    if usd_price is None or m2 is None:
        return None
    if usd_price <= 0 or m2 <= 0:
        return None
    return (usd_price / m2).quantize(Decimal("0.01"))


def backfill(apps, schema_editor):
    Observation = apps.get_model("watcher", "Observation")
    for obs in Observation.objects.filter(cost_per_m2__isnull=True).iterator():
        usd_price = obs.native_price if obs.native_currency == "USD" else obs.usd_equivalent
        m2 = obs.covered_m2 if obs.covered_m2 is not None else obs.total_m2
        cost = _cost_per_m2(usd_price, m2)
        if cost is not None:
            obs.cost_per_m2 = cost
            obs.save(update_fields=["cost_per_m2"])


def noop_reverse(apps, schema_editor):
    # Reversing would null out cost_per_m2 again -- data-preserving policy
    # says leave it be; nothing to undo.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('watcher', '0007_observation_cost_per_m2'),
    ]

    operations = [
        migrations.RunPython(backfill, noop_reverse),
    ]
