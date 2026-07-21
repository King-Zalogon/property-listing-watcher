"""Local-only UI: matches page, in-app control panel, and graceful shutdown."""
import os
import threading
import time

from django.conf import settings as dj_settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .forms import SearchCriteriaForm
from .models import (
    DuplicateFlag,
    Listing,
    ListingStatus,
    SearchCriteria,
    Site,
    SiteHealth,
)
from .services.manual_run import is_running, run_now
from .services.matching import all_matches


@login_required
def matches_view(request):
    matches = all_matches()
    paused_sites = SiteHealth.objects.filter(paused=True).select_related("site")
    return render(request, "watcher/matches.html",
                  {"active": "matches", "matches": matches, "paused_sites": paused_sites})


@login_required
def toggle_seen_view(request):
    """Persist a listing's "seen" flag from the Matches table (Prompt #20).

    Form-per-row POST (this app has no JS framework): the checkbox auto-submits
    on change, so the posted presence/absence of ``seen`` is the new state.
    login_required + CSRF, consistent with the rest of the panel.
    """
    if request.method != "POST":
        return redirect("watcher:matches")
    listing = get_object_or_404(Listing, pk=request.POST.get("listing_id"))
    listing.seen = bool(request.POST.get("seen"))
    listing.save(update_fields=["seen"])
    return redirect("watcher:matches")


@login_required
def criteria_view(request):
    criteria = SearchCriteria.objects.order_by("id").first()
    if criteria is None:
        messages.warning(request, "No search criteria exist yet. Run "
                                  "`python manage.py seed_data` or add one in admin.")
        return render(request, "watcher/criteria.html", {"active": "criteria", "form": None})

    if request.method == "POST":
        form = SearchCriteriaForm(request.POST)
        if form.is_valid():
            changes = form.apply(criteria)
            if changes:
                messages.success(request, "Saved. " + " · ".join(changes))
            else:
                messages.info(request, "No changes to save.")
            return redirect("watcher:criteria")
    else:
        form = SearchCriteriaForm(initial=SearchCriteriaForm.initial_from(criteria))
    return render(request, "watcher/criteria.html",
                  {"active": "criteria", "form": form, "criteria": criteria})


def _listing_card(listing):
    obs = listing.observations.first()
    return {
        "listing": listing,
        "price": (f"{obs.native_currency} {obs.native_price:.0f}"
                  if obs and obs.native_price is not None else "—"),
        "usd": obs.usd_price if obs else None,
        "m2": (f"{obs.match_m2} {obs.surface_kind}"
               if obs and obs.match_m2 is not None else "—"),
    }


@login_required
def duplicates_view(request):
    if request.method == "POST":
        flag = get_object_or_404(DuplicateFlag, pk=request.POST.get("flag_id"))
        decision = request.POST.get("decision")
        if decision == "confirm":
            flag.status = DuplicateFlag.Status.CONFIRMED
        elif decision == "reject":
            flag.status = DuplicateFlag.Status.REJECTED
        else:
            messages.error(request, "Unknown action.")
            return redirect("watcher:duplicates")
        flag.user_decision_at = timezone.now()
        flag.save(update_fields=["status", "user_decision_at"])
        messages.success(request, f"Flag #{flag.pk} marked {flag.get_status_display()}.")
        return redirect("watcher:duplicates")

    flags = (DuplicateFlag.objects.filter(status=DuplicateFlag.Status.PENDING)
             .select_related("listing_a__site", "listing_b__site"))
    pairs = [{"flag": f, "sides": [_listing_card(f.listing_a), _listing_card(f.listing_b)]}
             for f in flags]
    return render(request, "watcher/duplicates.html", {"active": "duplicates", "pairs": pairs})


@login_required
def sites_view(request):
    if request.method == "POST":
        site = get_object_or_404(Site, pk=request.POST.get("site_id"))
        site.enabled = not site.enabled
        site.save(update_fields=["enabled"])
        messages.success(request, f"{site.name} {'enabled' if site.enabled else 'disabled'}.")
        return redirect("watcher:sites")

    rows = []
    for site in Site.objects.all().select_related("health"):
        rows.append({
            "site": site,
            "health": getattr(site, "health", None),
            "active": site.listings.filter(status=ListingStatus.ACTIVE).count(),
            "reserved": site.listings.filter(status=ListingStatus.RESERVED).count(),
            "delisted": site.listings.filter(status=ListingStatus.DELISTED).count(),
        })
    return render(request, "watcher/sites.html", {"active": "sites", "rows": rows, "run_in_progress": is_running()})


@login_required
def run_site_view(request):
    """"Run now" (one site) / "Run all" (all enabled sites) from the Sites
    page -- a synchronous subprocess call to run_watch (Prompt #11 Part C).
    Manual, on-demand only; scheduled_run.bat + Task Scheduler remain the
    automatic path."""
    if request.method != "POST":
        return redirect("watcher:sites")

    site_id = request.POST.get("site_id")
    if site_id:
        site = get_object_or_404(Site, pk=site_id)
        label = site.name
        result = run_now(site_name=site.name)
    else:
        label = "All sites"
        result = run_now(site_name=None)

    if result.ok:
        messages.success(request, f"{label} — {result.message}")
    else:
        messages.error(request, f"{label} — {result.message}")
    return redirect("watcher:sites")


_NOTIFIER_LABELS = {
    "toast": "Desktop toast (local pop-up)",
    "email": "Self-email (Gmail SMTP)",
    "none": "Disabled",
}


@login_required
def settings_view(request):
    w = dj_settings.WATCHER
    notifier = w["NOTIFIER"]
    cfg = {
        "notifier": notifier,
        "notifier_label": _NOTIFIER_LABELS.get(notifier, notifier),
        "alert_to": w["ALERT_TO"],
        "smtp_host": w["SMTP_HOST"],
        "smtp_configured": bool(w["SMTP_USER"] and w["SMTP_PASSWORD"]),
        "uses_email": notifier == "email",
        "stale_hours": w["STALE_HOURS"],
        "fx_stale_days": w["FX_STALE_DAYS"],
        "heartbeat": w["HEARTBEAT_ENABLED"],
        "delist_after": w["DELIST_AFTER_MISSES"],
        "request_delay": w["REQUEST_DELAY_SECONDS"],
        "user_agent": w["USER_AGENT"],
    }
    return render(request, "watcher/settings.html", {"active": "settings", "cfg": cfg})


# --- graceful shutdown (unchanged from Prompt #7) ---------------------------

def _stop_server_soon():
    time.sleep(1.0)
    os._exit(0)


def shutdown_view(request):
    if request.method == "POST":
        threading.Thread(target=_stop_server_soon, daemon=True).start()
        return render(request, "watcher/shutdown_done.html")
    return render(request, "watcher/shutdown_confirm.html", {"active": ""})
