"""Typed ordering for the operations Sites table (issue #298)."""
from django.db.models import Count, F, Q
from django.db.models.functions import Lower
from django.urls import reverse
from django.utils.http import urlencode

from ..models import ListingStatus, Site
from .site_trends import degraded_sites

# Only these keys may reach order_by; dates/counts sort as their native types.
SORTS = {
    "site": ("Site", Lower("name"), "asc"),
    "platform": ("Platform", Lower("platform"), "asc"),
    "enabled": ("Enabled", F("enabled"), "desc"),
    "paused": ("Paused", F("health__paused"), "desc"),
    "last_run": ("Last run", F("health__last_run_at"), "desc"),
    "last_success": ("Last success", F("health__last_success_at"), "desc"),
    "active": ("Active", F("active_count"), "desc"),
    "reserved": ("Reserved", F("reserved_count"), "desc"),
    "delisted": ("Delisted", F("delisted_count"), "desc"),
}


def options(params):
    sort = params.get("sort", "site")
    if sort not in SORTS:
        return "site", "asc"
    direction = params.get("dir", SORTS[sort][2])
    if direction not in ("asc", "desc"):
        return "site", "asc"
    return sort, direction


def url(sort, direction):
    return reverse("watcher:sites") + "?" + urlencode({"sort": sort, "dir": direction})


def action_url(params):
    # Old callers with no sort parameters keep the original redirect.
    if "sort" not in params and "dir" not in params:
        return reverse("watcher:sites")
    return url(*options(params))


def headers(sort, direction):
    result = {}
    for key, (label, _, default) in SORTS.items():
        active = key == sort
        target = ("desc" if direction == "asc" else "asc") if active else default
        result[key] = {
            "url": url(key, target), "active": active,
            "aria_sort": ("ascending" if direction == "asc" else "descending") if active else "none",
            "title": f"Sort by {label}, {'ascending' if target == 'asc' else 'descending'}",
            "arrow": ("▲" if direction == "asc" else "▼") if active else "↕",
        }
    return result


def rows(sort, direction):
    sites = Site.objects.select_related("health").annotate(**{
        f"{status}_count": Count("listings", filter=Q(listings__status=status))
        for status in ListingStatus.values
    })
    expression = SORTS[sort][1]
    ordering = expression.asc(nulls_last=True) if direction == "asc" else expression.desc(nulls_last=True)
    sites = list(sites.order_by(ordering, Lower("name").asc(), "pk"))
    degraded = degraded_sites([s for s in sites if s.enabled])
    return [{
        "site": site, "health": getattr(site, "health", None),
        "active": site.active_count, "reserved": site.reserved_count,
        "delisted": site.delisted_count,
        "degraded": "; ".join(i.text() for i in degraded.get(site.id, [])),
    } for site in sites]
