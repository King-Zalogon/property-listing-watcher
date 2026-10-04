"""Recompute Listing.address_block_key after the Issue #43 normalizer fix.

Streets published inverted ("VEGA, NICETO, CNEL. al 5800 1º") were cut at the
first comma, losing the house number, so every listing on the street was keyed
plain "vega" and could be flagged as a duplicate of any other. The normalizer
now keeps the number ("vega niceto cnel 5800"). Ingest re-keys a listing each
time it is seen again; this re-syncs the stored keys at once, importing the
live normalizer for the same reason as 0011 (a copy here could drift from it).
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
        ('watcher', '0017_config_proposal'),
    ]

    operations = [
        migrations.RunPython(recompute, migrations.RunPython.noop),
    ]
