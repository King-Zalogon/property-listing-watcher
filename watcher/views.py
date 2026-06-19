"""Local-only UI: a single "new matches" page (kickstart §4)."""
from django.shortcuts import render

from .models import SiteHealth
from .services.matching import all_matches


def matches_view(request):
    matches = all_matches()
    paused_sites = SiteHealth.objects.filter(paused=True).select_related("site")
    return render(
        request,
        "watcher/matches.html",
        {"matches": matches, "paused_sites": paused_sites},
    )
