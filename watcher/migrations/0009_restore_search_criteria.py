"""Restore the "Viviendas en Venta" SearchCriteria from a prior session.

Recovered from an uncommitted stash (batch-agency-onboarding branch, Prompt
#10 housekeeping) rather than lost: broader neighborhood coverage, a wider
price band, and an explicit property-type list than the v1 seed default
(watcher.management.commands.seed_data). Data-preserving: get_or_create by
name, so this is a no-op if a criteria with this name already exists (e.g.
re-running on a DB that already has it).
"""
from django.db import migrations


def restore(apps, schema_editor):
    SearchCriteria = apps.get_model("watcher", "SearchCriteria")
    SearchCriteria.objects.get_or_create(
        name="Viviendas en Venta",
        defaults=dict(
            enabled=True,
            neighborhoods=[
                "Villa Urquiza", "Urquiza", "Colegiales", "Saavedra",
                "Coghlan", "Nuñez", "Nunez", "Belgrano",
            ],
            operation_type="sale",
            price_currency="USD",
            price_min="40000.00",
            price_max="90000.00",
            m2_min="30.00",
            m2_max=None,
            property_types=["Casa", "PH", "Depto", "Dpto", "Departamento"],
            rooms_min=None,
            rooms_max=None,
        ),
    )


def noop_reverse(apps, schema_editor):
    # Data-preserving policy: don't delete a real search criteria on reverse.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('watcher', '0008_backfill_cost_per_m2'),
    ]

    operations = [
        migrations.RunPython(restore, noop_reverse),
    ]
