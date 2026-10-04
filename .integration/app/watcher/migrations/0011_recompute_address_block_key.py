"""Recompute Listing.address_block_key after the Prompt #21 normalizer fix.

The pre-#21 normalizer took the FIRST digit-run as the house number, so every
Argentine date-named street ("25 de Mayo al 700", "11 de Septiembre 2800",
"3 de Febrero ...") collapsed to the single degenerate key "0" and cross-matched
all of them. The corrected `address_block_key` finds the number that follows a
real street name and declines street-less/intersection addresses. Stored keys
written by the old code are now stale, so re-derive them from address_block.

Unlike the 0008 cost_per_m2 backfill (a one-line arithmetic formula inlined for
migration hygiene), the address normalizer is a substantial accent-folding /
tokenizing routine; replicating it here would risk the copy drifting from the
real one. Since this backfill only ever transforms rows that already exist on
an installed DB (a fresh migrate has no listings yet -- those are keyed at
ingest by the live function), importing the current normalizer is the faithful
way to say "re-sync stored keys to the corrected function".
"""
from django.db import migrations

from watcher.normalize import address_block_key


def recompute(apps, schema_editor):
    Listing = apps.get_model("watcher", "Listing")
    for listing in Listing.objects.all().iterator():
        new_key = address_block_key(listing.address_block)
        if new_key != listing.address_block_key:
            listing.address_block_key = new_key
            listing.save(update_fields=["address_block_key"])


def noop_reverse(apps, schema_editor):
    # The old keys were buggy; there is nothing worth restoring on reverse.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('watcher', '0010_alter_site_platform'),
    ]

    operations = [
        migrations.RunPython(recompute, noop_reverse),
    ]
