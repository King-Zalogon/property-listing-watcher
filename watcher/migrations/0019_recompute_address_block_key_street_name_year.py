"""Recompute Listing.address_block_key after the Issue #25 normalizer fix.

A street whose name embeds a date with year ("15 de Noviembre de 1889 2400") was
keyed on the year ("15 de noviembre de 1800") instead of the house number. The
normalizer now skips the year; this re-syncs the stored keys at once (ingest only
re-keys a listing when it is seen again), importing the live normalizer for the
same reason as 0011/0018 (a copy here could drift from it).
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


class Migration(migrations.Migration):

    dependencies = [
        ('watcher', '0018_recompute_address_block_key_inverted_streets'),
    ]

    operations = [
        migrations.RunPython(recompute, migrations.RunPython.noop),
    ]
