"""Bounded observation retention (data-preserving).

Keeps at least ``keep`` most-recent observations per listing AND anything newer
than ``days``; deletes only rows beyond both. The latest observation of any
listing is never removed.
"""
from datetime import timedelta

from django.utils import timezone

from ..models import Listing, Observation


def prune_observations(keep, days, *, now=None, dry_run=False):
    now = now or timezone.now()
    cutoff = now - timedelta(days=days)
    total = 0
    for listing in Listing.objects.all():
        rows = list(listing.observations.order_by("-scraped_at").values_list("id", "scraped_at"))
        to_delete = []
        for i, (oid, ts) in enumerate(rows):
            if i == 0:          # never the latest
                continue
            if i < keep:        # within the per-listing minimum
                continue
            if ts >= cutoff:    # within the time window
                continue
            to_delete.append(oid)
        total += len(to_delete)
        if to_delete and not dry_run:
            Observation.objects.filter(id__in=to_delete).delete()
    return total
