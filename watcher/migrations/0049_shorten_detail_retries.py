"""Recover the original attempt time from the previous 6h to 7d retry schedule."""
from datetime import timedelta

from django.db import migrations
from django.db.models import F
from django.utils import timezone


def shorten_retries(apps, schema_editor):
    refresh = apps.get_model("watcher", "DetailRefresh")
    pending = refresh.objects.using(schema_editor.connection.alias).filter(retry_at__gt=timezone.now())
    for failures, hours in enumerate((6, 12, 24, 48, 96, 168), start=1):
        pending.filter(failures=failures).update(retry_at=F("retry_at") - timedelta(hours=hours - 1))


class Migration(migrations.Migration):
    dependencies = [("watcher", "0048_canonical_property_type")]
    operations = [migrations.RunPython(shorten_retries, migrations.RunPython.noop)]
