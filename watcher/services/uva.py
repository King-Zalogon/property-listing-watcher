"""The UVA index (ARS per UVA) from the BCRA (Issue #237), kept per day in ``UvaDaily``.

One GET per refresh to the BCRA's public, keyless "Principales variables" API, from the day after the newest
stored value (the last ``FIRST_DAYS`` days the first time). Never during a crawl: ``cycle`` runs it after the
crawl, once a day at most (``UVA_EVERY_DAYS``). A stored day is never overwritten.
"""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings

from .currency import _http_get_json

FIRST_DAYS = 90
KEY = "uva_at"


def parse_series(data):
    """[(date, value)] from a BCRA series response, oldest first. v4.0 nests the points in
    ``results[].detalle[]``; v3.0 lists them in ``results[]``. Anything unreadable is skipped."""
    results = data.get("results") if isinstance(data, dict) else None
    points = []
    for item in results if isinstance(results, list) else []:
        if not isinstance(item, dict):
            continue
        detail = item.get("detalle")
        points.extend(detail if isinstance(detail, list) else [item])
    out = {}
    for p in points:
        if not isinstance(p, dict):
            continue
        try:
            day = date.fromisoformat(str(p.get("fecha", ""))[:10])
            value = Decimal(str(p.get("valor")))
        except (ValueError, InvalidOperation):
            continue
        if value.is_finite() and value > 0:
            out[day] = value
    return sorted(out.items())


def refresh(today=None, get_json=None):
    """Add the UVA days the table does not have yet. Returns (days in the response, added)."""
    from ..models import UvaDaily

    today = today or date.today()
    newest = UvaDaily.objects.order_by("-date").values_list("date", flat=True).first()
    since = newest + timedelta(days=1) if newest else today - timedelta(days=FIRST_DAYS)
    if since > today:
        return 0, 0
    url = settings.WATCHER["UVA_URL"].format(id=settings.WATCHER["UVA_BCRA_ID"], desde=since.isoformat(),
                                             hasta=today.isoformat())
    series = [(d, v) for d, v in parse_series((get_json or _http_get_json)(url)) if since <= d <= today]
    have = set(UvaDaily.objects.filter(date__gte=since).values_list("date", flat=True))
    new = [UvaDaily(date=d, value=v) for d, v in series if d not in have]
    UvaDaily.objects.bulk_create(new, ignore_conflicts=True)
    return len(series), len(new)


def due(now=None):
    """True when the index was never refreshed, or not for ``UVA_EVERY_DAYS`` (0 disables it)."""
    from django.utils import timezone

    from ..models import SyncState

    every = settings.WATCHER.get("UVA_EVERY_DAYS", 1)
    if every <= 0:
        return False
    row = SyncState.objects.filter(key=KEY).first()
    return row is None or row.updated_at < (now or timezone.now()) - timedelta(days=every)


def mark_refreshed():
    from ..models import SyncState

    SyncState.objects.update_or_create(key=KEY, defaults={"value": date.today().isoformat()})
