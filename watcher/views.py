"""Local-only UI: the "new matches" page + a graceful shutdown control."""
import os
import threading
import time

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


def _stop_server_soon():
    """Stop the dev server shortly after the response is flushed.

    The launcher runs `runserver --noreload`, so this is a single process and
    os._exit reliably stops it (no reloader child to respawn it). The brief
    delay lets the confirmation page reach the browser first.
    """
    time.sleep(1.0)
    os._exit(0)


def shutdown_view(request):
    """GET shows a confirmation; POST stops the local server."""
    if request.method == "POST":
        threading.Thread(target=_stop_server_soon, daemon=True).start()
        return render(request, "watcher/shutdown_done.html")
    return render(request, "watcher/shutdown_confirm.html")
