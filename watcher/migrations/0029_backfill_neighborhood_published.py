"""Keep what each site published, and use the official barrio name (Issue #224)."""
from django.db import migrations


def forward(apps, schema_editor):
    from watcher.geo.barrios import canonical_barrio

    Listing = apps.get_model("watcher", "Listing")
    changed = []
    for li in Listing.objects.exclude(neighborhood="").only("id", "neighborhood"):
        li.neighborhood_published = li.neighborhood
        li.neighborhood = canonical_barrio(li.neighborhood) or li.neighborhood
        li.neighborhood_source = "published"
        changed.append(li)
    Listing.objects.bulk_update(changed, ["neighborhood", "neighborhood_published", "neighborhood_source"],
                                batch_size=500)


def backward(apps, schema_editor):
    Listing = apps.get_model("watcher", "Listing")
    for li in Listing.objects.exclude(neighborhood_published=""):
        li.neighborhood = li.neighborhood_published
        li.save(update_fields=["neighborhood"])
    Listing.objects.filter(neighborhood_source="inferred").update(neighborhood="")


class Migration(migrations.Migration):
    dependencies = [("watcher", "0028_listing_neighborhood_source")]
    operations = [migrations.RunPython(forward, backward)]
