"""Local-only UI: matches page, in-app control panel, and graceful shutdown."""
import os
import threading
import time
from datetime import timedelta

from django.conf import settings as dj_settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.defaultfilters import floatformat
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.http import url_has_allowed_host_and_scheme, urlencode
from django.views.decorators.http import require_GET

from .forms import SearchCriteriaForm
from .identity.resolve import resolve as resolve_identities
from .models import (
    ConfigProposal,
    DuplicateFlag,
    Listing,
    ManualRunRequest,
    RosterCandidate,
    SearchCriteria,
    Site,
    SiteHealth,
    SiteRun,
    WatchRun,
)
from .services import all_listings, manual_sync, run_log, site_trends, sites_order
from .services.config_repair import apply_proposal, dismiss_proposal
from .services.manual_run import is_running, run_now
from .services.matching import (
    SORTS,
    all_matches,
    area_comparison,
    changes_since,
    effective_direction,
    hidden_seen_count,
    triage,
)
from .services.price_history import build_chart, price_points
from .services.roster_triage import reject_candidate

# Two Matches loads closer together than this count as the same visit, so a
# reload doesn't wipe the "since your last visit" summary.
VISIT_GAP = timedelta(minutes=30)


def _previous_visit(request):
    """When the user last looked at Matches, before the current visit (None on
    the first visit). Kept in the session (DB-backed, survives restarts)."""
    now, session = timezone.now(), request.session
    last = parse_datetime(session.get("matches_last_visit") or "")
    if last is None or now - last > VISIT_GAP:
        session["matches_prev_visit"] = last.isoformat() if last else None
    session["matches_last_visit"] = now.isoformat()
    return parse_datetime(session.get("matches_prev_visit") or "")


def _freshness_context():
    return {"freshness": run_log.freshness(), "stale_hours": dj_settings.WATCHER["STALE_HOURS"]}


def _sort_headers(show, sort, direction, search, hide_seen, changed_only):
    """Per sortable column: the header link and its state (Issue #45). A click keeps
    every other filter; on the active column it flips the direction, elsewhere it
    sorts by that column's default direction."""
    base = {"show": show}
    if search is not None:
        base["search"] = search
    if hide_seen:
        base["hide_seen"] = "1"
    if changed_only:
        base["changed"] = "1"
    headers = {}
    for key, (label, _value, default) in SORTS.items():
        active = key == sort
        target = ("desc" if direction == "asc" else "asc") if active else default
        headers[key] = {
            "url": "?" + urlencode({**base, "sort": key, "dir": target}),
            "active": active,
            "direction": direction if active else None,
            "aria_sort": ({"asc": "ascending", "desc": "descending"}[direction] if active else "none"),
            "arrow": ("▲" if direction == "asc" else "▼") if active else "",
            "title": f"Sort by {label}, {'ascending' if target == 'asc' else 'descending'}",
        }
    return headers


@login_required
def matches_view(request):
    show = request.GET.get("show", "open")
    searches = list(SearchCriteria.objects.filter(enabled=True).order_by("id"))
    try:
        search = int(request.GET.get("search", ""))
    except ValueError:
        search = None
    sort = request.GET.get("sort", "cost_m2")
    if sort not in SORTS:
        sort = "cost_m2"
    direction = request.GET.get("dir")
    direction = direction if direction in ("asc", "desc") else None
    # "Hide seen" is remembered per browser session (Issue #46): an explicit 0/1 in the URL
    # sets it, an absent param falls back to the last choice (default off).
    raw_hide = request.GET.get("hide_seen")
    if raw_hide in ("0", "1"):
        request.session["matches_hide_seen"] = raw_hide == "1"
    hide_seen = bool(request.session.get("matches_hide_seen", False))
    everything = all_matches()
    since = _previous_visit(request)
    new_ids, drop_ids = changes_since(everything, since)
    changed_only = request.GET.get("changed") == "1"
    if changed_only:
        everything_view = [m for m in everything if m.listing.id in new_ids | drop_ids]
    else:
        everything_view = everything
    matches, dismissed_count = triage(everything_view, show=show, sort=sort, direction=direction,
                                      hide_seen=hide_seen, search=search)
    sort_headers = _sort_headers(show, sort, effective_direction(sort, direction),
                                 search, hide_seen, changed_only)
    paused_sites = list(SiteHealth.objects.filter(paused=True).select_related("site"))
    for h in paused_sites:
        h.proposal = h.site.config_proposals.filter(status=ConfigProposal.Status.PENDING).first()
    return render(request, "watcher/matches.html", {
        "active": "matches", "matches": matches, "total": len(everything),
        "dismissed_count": dismissed_count,
        "open_count": sum(1 for m in everything
                          if not m.dismissed and (search is None or search in m.search_ids)),
        "paused_sites": paused_sites,
        "show": show, "sort": sort, "hide_seen": hide_seen,
        "dir_param": direction,
        "seen_count": hidden_seen_count(everything_view, show, search),
        "sorts": [(k, label) for k, (label, *_) in SORTS.items()],
        "sort_headers": sort_headers,
        "sort_dir": sort_headers[sort],   # Issue #69: the filter bar's direction toggle
        "searches": searches, "search": search,
        "since": since, "new_since": len(new_ids), "drops_since": len(drop_ids),
        "changed_only": changed_only, "new_ids": new_ids, "drop_ids": drop_ids,
        "filtered": show != "open" or hide_seen or search is not None or changed_only,
        **_freshness_context()})


@login_required
def all_listings_view(request):
    """Every active/reserved listing, matching a search or not (Issue #137), so listings with no
    neighborhood (which can never match a neighborhood filter) can still be reviewed."""
    rows = all_listings.all_rows()
    hoods, missing = all_listings.neighborhood_options(rows)
    neighborhood = request.GET.get("hood", "")
    try:
        site = int(request.GET.get("site", ""))
    except ValueError:
        site = None
    matching = request.GET.get("match", "")
    matching = matching if matching in ("yes", "no") else ""
    sort = request.GET.get("sort", "newest")
    sort = sort if sort in all_listings.SORTS else "newest"
    direction = request.GET.get("dir")
    direction = direction if direction in ("asc", "desc") else all_listings.SORTS[sort][2]
    filtered = all_listings.filter_rows(rows, neighborhood, site, matching)
    filtered = all_listings.sort_rows(filtered, sort, direction)
    try:
        page = max(1, int(request.GET.get("page", "1")))
    except ValueError:
        page = 1
    # Rows per page: the request's choice, else the last one this session picked, else 50.
    try:
        asked = int(request.GET.get("size", ""))
    except ValueError:
        asked = None
    if asked in all_listings.PAGE_SIZES:
        request.session["all_listings_size"] = asked
    size = request.session.get("all_listings_size", all_listings.DEFAULT_PAGE_SIZE)
    if size not in all_listings.PAGE_SIZES:
        size = all_listings.DEFAULT_PAGE_SIZE
    pages = all_listings.page_count(len(filtered), size)
    page = min(page, pages)
    keep = {k: v for k, v in (("hood", neighborhood), ("site", site), ("match", matching),
                              ("sort", sort), ("dir", direction), ("size", size)) if v not in ("", None)}
    return render(request, "watcher/all_listings.html", {
        "size": size, "sizes": all_listings.PAGE_SIZES, "page": page, "pages": pages,
        "page_links": [(n, "?" + urlencode({**keep, "page": n}) if n else None)
                       for n in all_listings.page_window(page, pages)],
        "active": "all", "rows": filtered[(page - 1) * size:page * size], "total": len(rows),
        "count": len(filtered), "first": (page - 1) * size + 1, "last": min(page * size, len(filtered)),
        "hoods": hoods, "no_hood_count": missing, "no_hood": all_listings.NO_NEIGHBORHOOD,
        "hood": neighborhood, "sites": Site.objects.order_by("name"), "site": site,
        "matching": matching, "sort": sort, "dir": direction,
        "sorts": [(k, label) for k, (label, *_) in all_listings.SORTS.items()],
        "prev_url": ("?" + urlencode({**keep, "page": page - 1})) if page > 1 else None,
        "next_url": ("?" + urlencode({**keep, "page": page + 1})) if page * size < len(filtered) else None,
        **_freshness_context()})


def _money(currency, amount):
    return f"{currency} {floatformat(amount, '0g')}"


@login_required
def listing_view(request, pk):
    """One listing: current figures, price-history chart, change table, and
    any cross-site duplicates (pending or confirmed)."""
    listing = get_object_or_404(Listing.objects.select_related("site"), pk=pk)
    obs = listing.observations.first()
    points = price_points(listing)
    # Two renderings: SVG text scales with its viewBox, so a phone gets its own
    # narrower geometry instead of a shrunk desktop chart (CSS picks one).
    chart = build_chart(points, listing.last_seen)
    chart_sm = build_chart(points, listing.last_seen, width=360, height=220, left=56,
                           x_tick_count=2)
    first, last = (points[0], points[-1]) if points else (None, None)
    total_pct = None
    if first and first.currency == last.currency and first.price and len(points) > 1:
        total_pct = float((last.price - first.price) / first.price * 100)
    flags = (DuplicateFlag.objects.filter(Q(listing_a=listing) | Q(listing_b=listing))
             .exclude(status=DuplicateFlag.Status.REJECTED)
             .select_related("listing_a__site", "listing_b__site"))
    twins = [{"flag": f, "other": f.listing_b if f.listing_a_id == listing.pk else f.listing_a}
             for f in flags]
    return render(request, "watcher/listing.html", {
        "active": "matches", "listing": listing, "obs": obs, "points": points,
        "changes": list(reversed(points)), "chart": chart, "chart_sm": chart_sm,
        "total_pct": total_pct, "days_listed": (listing.last_seen - listing.first_seen).days,
        "observation_count": listing.observations.count(), "twins": twins,
        "current_price": _money(last.currency, last.price) if last else None,
        **dict(zip(("area", "vs_area_pct"), area_comparison(listing, obs), strict=True)),
    })


@login_required
def runs_view(request):
    runs = (WatchRun.objects.prefetch_related("site_runs")
            .annotate(site_runs_total=Count("site_runs"),
                      sites_ok=Count("site_runs", filter=Q(site_runs__outcome=SiteRun.Outcome.OK)),
                      total_new=Sum("site_runs__new_count", default=0),
                      total_price_changes=Sum("site_runs__price_changes", default=0),
                      total_delisted=Sum("site_runs__delisted", default=0))
            # Explicit: Meta.ordering is ignored on GROUP BY (annotated) queries.
            .order_by("-started_at", "-id")[:50])
    return render(request, "watcher/runs.html", {
        "active": "runs", "runs": runs,
        "retain_days": dj_settings.WATCHER["RETAIN_RUNS_DAYS"], **_freshness_context()})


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
    listing.triage_updated_at = timezone.now()
    listing.save(update_fields=["seen", "triage_updated_at"])
    return _back(request)


def _back(request):
    """Redirect to the posted same-host ``next`` URL (keeps the Matches
    filters or returns to the listing page), else to Matches."""
    nxt = request.POST.get("next")
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
        return redirect(nxt)
    return redirect("watcher:matches")


@login_required
def triage_view(request):
    """Dismiss / restore a listing, or save its private note (POST only)."""
    if request.method != "POST":
        return redirect("watcher:matches")
    listing = get_object_or_404(Listing, pk=request.POST.get("listing_id"))
    action = request.POST.get("action")
    listing.triage_updated_at = timezone.now()
    if action == "dismiss":
        listing.dismissed_at = timezone.now()
        listing.save(update_fields=["dismissed_at", "triage_updated_at"])
        messages.success(request, f"Dismissed {listing.address_block or listing.property_type}. "
                                  "It comes back if the price drops.")
    elif action == "restore":
        listing.dismissed_at = None
        listing.save(update_fields=["dismissed_at", "triage_updated_at"])
        messages.success(request, f"Restored {listing.address_block or listing.property_type}.")
    elif action == "note":
        listing.note = (request.POST.get("note") or "").strip()[:2000]
        listing.save(update_fields=["note", "triage_updated_at"])
        messages.success(request, "Note saved." if listing.note else "Note cleared.")
    else:
        messages.error(request, "Unknown action.")
    return _back(request)


@login_required
def criteria_view(request):
    """Saved searches: pick one (``?id=``, default the first) and edit it.

    A listing matches if it satisfies *any* enabled search; the Matches page
    labels which one(s)."""
    searches = list(SearchCriteria.objects.order_by("id"))
    if not searches:
        return render(request, "watcher/criteria.html",
                      {"active": "criteria", "form": None, "searches": []})
    selected = request.GET.get("id")
    criteria = next((c for c in searches if str(c.pk) == selected), searches[0])

    if request.method == "POST":
        form = SearchCriteriaForm(request.POST)
        if form.is_valid():
            changes = form.apply(criteria)
            if changes:
                messages.success(request, f"Saved “{criteria.name}”. " + " · ".join(changes))
            else:
                messages.info(request, "No changes to save.")
            return redirect(f"{reverse('watcher:criteria')}?id={criteria.pk}")
    else:
        form = SearchCriteriaForm(initial=SearchCriteriaForm.initial_from(criteria))
    return render(request, "watcher/criteria.html", {
        "active": "criteria", "form": form, "criteria": criteria, "searches": searches})


@login_required
def criteria_add_view(request):
    """Create a search (POST). ``copy_from`` duplicates an existing one."""
    if request.method != "POST":
        return redirect("watcher:criteria")
    source = SearchCriteria.objects.filter(pk=request.POST.get("copy_from")).first()
    if source:
        new = source
        new.pk = None
        new.name = f"{source.name} (copy)"[:120]
    else:
        new = SearchCriteria(name="New search")
    # New searches start disabled so a half-edited one never changes Matches.
    new.enabled = False
    new.save()
    messages.success(request, f"Created “{new.name}”. It stays off until you enable it.")
    return redirect(f"{reverse('watcher:criteria')}?id={new.pk}")


@login_required
def criteria_delete_view(request):
    if request.method != "POST":
        return redirect("watcher:criteria")
    criteria = get_object_or_404(SearchCriteria, pk=request.POST.get("id"))
    messages.success(request, f"Deleted “{criteria.name}”.")
    criteria.delete()
    return redirect("watcher:criteria")


def _listing_card(listing):
    obs = listing.observations.first()
    return {
        "listing": listing,
        "price": (f"{obs.native_currency} {floatformat(obs.native_price, '0g')}"
                  if obs and obs.native_price is not None else "—"),
        "usd": obs.usd_price if obs else None,
        "m2": (f"{floatformat(obs.match_m2, '-2')} m² {obs.surface_kind}"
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
        # The owner's call is a constraint the identity model never overrides (Issue #232).
        flag.decided_by = DuplicateFlag.DecidedBy.HUMAN
        flag.save(update_fields=["status", "user_decision_at", "decided_by"])
        resolve_identities()
        messages.success(request, f"Flag #{flag.pk} marked {flag.get_status_display()}.")
        return redirect("watcher:duplicates")

    def pairs(status):
        flags = (DuplicateFlag.objects.filter(status=status)
                 .select_related("listing_a__site", "listing_b__site").order_by("-score", "pk"))
        return [{"flag": f, "evidence": _evidence(f),
                 "sides": [_listing_card(f.listing_a), _listing_card(f.listing_b)]} for f in flags]
    return render(request, "watcher/duplicates.html", {
        "active": "duplicates", "pairs": pairs(DuplicateFlag.Status.PENDING),
        "auto_pairs": pairs(DuplicateFlag.Status.AUTO)})


_EVIDENCE_LABELS = {
    "door": {"exact": "same door number", "block": "same block (door not exact)"},
    "m2": {"le1": "m² within 1%", "le3": "m² within 3%", "le6": "m² within 6%", "gt6": "m² differ > 6%",
           "basis_ok": "covered vs total m², consistent", "basis_bad": "m² contradict each other"},
    "rooms": {"eq": "same rooms", "diff": "different rooms"},
    "price": {"le1": "price within 1%", "le5": "price within 5%", "le12": "price within 12%",
              "gt12": "price differs > 12%"},
    "agency": {"same": "same publishing agency", "diff": "different agencies"},
}


def _evidence(flag):
    """The model's per-feature weights as readable chips, strongest first (Issue #232)."""
    feats = [f for f in (flag.explanation or {}).get("features", []) if f.get("level")]
    return [{"text": _EVIDENCE_LABELS.get(f["feature"], {}).get(f["level"], f"{f['feature']} {f['level']}"),
             "weight": f["weight"], "positive": f["weight"] >= 0}
            for f in sorted(feats, key=lambda f: -abs(f["weight"]))]


@login_required
def sites_view(request):
    if request.method == "POST":
        site = get_object_or_404(Site, pk=request.POST.get("site_id"))
        site.enabled = not site.enabled
        site.save(update_fields=["enabled"])
        messages.success(request, f"{site.name} {'enabled' if site.enabled else 'disabled'}.")
        return redirect(sites_order.action_url(request.POST))

    params = request.GET if request.GET else request.session.get("sites_order", {})
    sort, direction = sites_order.options(params)
    request.session["sites_order"] = {"sort": sort, "dir": direction}
    rows = sites_order.rows(sort, direction)
    run_in_progress = is_running()
    latest_manual_request = ManualRunRequest.objects.select_related("watch_run").first()
    return render(request, "watcher/sites.html", {
        "active": "sites", "rows": rows,
        "sort": sort, "dir": direction,
        "sorts": [(key, label) for key, (label, _, _) in sites_order.SORTS.items()],
        "sort_headers": sites_order.headers(sort, direction),
        "run_in_progress": run_in_progress,
        "manual_run_status": _manual_run_status(latest_manual_request),
        "sync_in_progress": manual_sync.is_running(),
        "pending_candidates": RosterCandidate.objects.filter(
            status=RosterCandidate.Status.NEEDS_REVIEW).count(),
        **_freshness_context(),
    })


@login_required
def site_health_view(request, pk):
    """One site's recent runs and whether it is below its usual numbers (Issue #225)."""
    site = get_object_or_404(Site.objects.select_related("health"), pk=pk)
    runs = site_trends.complete_runs(site)
    recent = []
    for sr in (SiteRun.objects.filter(site=site).select_related("run")
               .order_by("-run__started_at", "-id")[:30]):
        q = sr.quality_metrics or {}
        cover = [q.get(k) for k in ("price_coverage", "area_coverage", "location_coverage", "type_coverage")]
        recent.append({"sr": sr, "valid": q.get("valid_count", sr.seen if sr.outcome == SiteRun.Outcome.OK else None),
                       "coverage": " / ".join("—" if v is None else f"{v:.0%}" for v in cover)
                       if any(v is not None for v in cover) else ""})
    return render(request, "watcher/site_health.html", {
        "active": "sites", "site": site, "health": getattr(site, "health", None),
        "issues": site_trends.degradations(runs), "baseline_runs": max(len(runs) - 1, 0),
        "min_baseline": site_trends.MIN_BASELINE, "recent": recent, **_freshness_context(),
    })


def _manual_run_status(manual_request):
    if manual_request is None:
        return None
    run = manual_request.watch_run
    site_runs = list(run.site_runs.all()) if run else []
    state = manual_request.status
    if state == ManualRunRequest.Status.DONE:
        state = "partial" if run and run.status == WatchRun.Status.PARTIAL else "completed"
    return {
        "id": manual_request.pk,
        "state": state,
        "error": manual_request.error,
        "requested_at": manual_request.requested_at.isoformat(),
        "started_at": manual_request.started_at.isoformat() if manual_request.started_at else None,
        "current_site": run.current_site if run else "",
        "current_site_started_at": (
            run.current_site_started_at.isoformat()
            if run and run.current_site_started_at else None
        ),
        "sites_done": len(site_runs),
        "sites_total": run.sites_total if run else 0,
        "results": [
            {
                "site": site_run.site_name,
                "outcome": site_run.get_outcome_display(),
                "seen": site_run.seen,
                "new": site_run.new_count,
                "price_changes": site_run.price_changes,
                "error": site_run.error,
                "note": site_run.note,
            }
            for site_run in site_runs
        ],
    }


@login_required
@require_GET
def manual_run_status_view(request):
    """Read-only status for the latest local manual crawl; never exposes listing data."""
    manual_request = ManualRunRequest.objects.select_related("watch_run").first()
    payload = _manual_run_status(manual_request) or {
        "state": "idle", "sites_done": 0, "sites_total": 0, "results": [],
    }
    response = JsonResponse(payload)
    response["Cache-Control"] = "no-store"
    return response


@login_required
def sync_agencies_view(request):
    """"Check for new agencies" (Prompt #24 Part B): trigger the roster-sync
    subprocess, then send the user to the needs-review list. Manual/on-demand,
    login-required; scheduled crawling is unaffected."""
    if request.method != "POST":
        return redirect("watcher:sites")
    result = manual_sync.sync_now()
    (messages.success if result.ok else messages.error)(request, result.message)
    return redirect("watcher:candidates")


@login_required
def candidates_view(request):
    """Needs-review roster candidates with per-row Approve/Reject (Prompt #24 C)."""
    if request.method == "POST":
        cand = get_object_or_404(RosterCandidate, pk=request.POST.get("candidate_id"))
        action = request.POST.get("action")
        if action == "approve":
            ok, msg = manual_sync.approve_now(cand.pk)
        elif action == "reject":
            ok, msg = reject_candidate(cand, reason=(request.POST.get("reason") or "").strip())
        else:
            messages.error(request, "Unknown action.")
            return redirect("watcher:candidates")
        (messages.success if ok else messages.warning)(request, msg)
        return redirect("watcher:candidates")

    pending = RosterCandidate.objects.filter(status=RosterCandidate.Status.NEEDS_REVIEW)
    recent = RosterCandidate.objects.exclude(
        status=RosterCandidate.Status.NEEDS_REVIEW)[:20]
    return render(request, "watcher/candidates.html", {
        "active": "candidates", "pending": pending, "recent": recent,
        "sync_in_progress": manual_sync.is_running(),
    })


@login_required
def repair_view(request):
    """Apply or dismiss a replacement config proposed for a paused site."""
    if request.method == "POST":
        proposal = get_object_or_404(ConfigProposal, pk=request.POST.get("proposal_id"),
                                     status=ConfigProposal.Status.PENDING)
        if request.POST.get("action") == "apply":
            messages.success(request, apply_proposal(proposal))
        elif request.POST.get("action") == "dismiss":
            messages.info(request, dismiss_proposal(proposal))
        else:
            messages.error(request, "Unknown action.")
    return redirect("watcher:matches")


@login_required
def run_site_view(request):
    """"Run now" (one site) / "Run all" (all enabled sites) from the Sites
    page -- enqueue a durable background crawl request.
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
    return redirect(sites_order.action_url(request.POST))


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
