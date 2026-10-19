"""Instant push alerts (Issue #239): one rich message per **unit**, sent at the end of the run.

The run summary (``alerts.run_alerts``) still goes out as before; this is the fast channel, for
being first on a good listing. Rules:

* **Once per Property** (#232): three agencies publishing one flat send one message, keyed on the
  Property; a duplicate listing that shows up later sends nothing.
* A price cut on a match is pushed when ``PUSH_PRICE_DROPS`` is on and the cut is at least
  ``PUSH_MIN_DROP_PCT``, once per unit and price.
* The same sites stay quiet as for the summary (failed quality, timed out, on probation), and
  dismissed listings never push.
* **Quiet hours** hold messages (nothing is recorded), so they go out on the first run after.
* More than ``PUSH_MAX_PER_RUN`` units in one run (a new site, a first crawl): the best ones by
  price vs. estimate are pushed and one more message counts the rest. A flood never reaches the phone.
* An event is recorded only once a channel accepted it, so a failed send is retried next run.
* Off unless ``PW_PUSH`` names a channel with its secrets (``notify.push.configured_channels``).
"""
from datetime import timedelta
from types import SimpleNamespace

from django.conf import settings
from django.template.defaultfilters import floatformat
from django.urls import reverse
from django.utils import timezone

from ..models import Listing, ListingStatus, ListingValuation, Notification, ValuationRun, WatchRun
from ..notify.push import PushMessage, configured_channels
from .alerts import price_drops_of, quiet_sites
from .matching import all_matches

NEW, DROP, HEARTBEAT = "push_new", "push_drop", "push_heartbeat"


def unit_of(listing):
    return f"p{listing.property_id}" if listing.property_id else f"l{listing.pk}"


def in_quiet_hours(now, spec):
    """``spec`` "23-8" = from 23:00 to 08:00 local time (wraps midnight); "" = never quiet."""
    if not spec:
        return False
    start, _, end = spec.partition("-")
    start, end, hour = int(start), int(end), timezone.localtime(now).hour
    return start <= hour < end if start < end else hour >= start or hour < end


def _usd(v):
    return f"USD {floatformat(v, '0g')}"


def _viewer_url(listing):
    web = settings.WATCHER.get("WEB_URL", "")
    if web:
        return f"{web}/#/listing/{listing.pk}"
    return settings.WATCHER["APP_URL"] + reverse("watcher:listing", args=[listing.pk])


def shown_estimates():
    """{listing id: ListingValuation} from the latest valuation run, only if it passed its gate.
    Flags only (``run.flags_shown``): the same objects with no estimate or ceiling, so a message can
    only say "below expected" (option B, 2026-10-14)."""
    run = ValuationRun.objects.order_by("-created_at", "-id").first()
    if run is None or not (run.passed or run.flags_shown):
        return {}
    rows = ListingValuation.objects.filter(run=run)
    if run.passed:
        return {v.listing_id: v for v in rows}
    return {v.listing_id: SimpleNamespace(estimate_usd=None, low_usd=v.low_usd, high_usd=None) for v in rows}


def deal_line(match, valuation):
    if valuation is None or match.usd_price is None:
        return ""
    if valuation.estimate_usd is None:                    # flags only: no price to quote
        return ("⬇ Por debajo de lo esperado para unidades parecidas: revisalo."
                if match.usd_price < valuation.low_usd else "")
    rng = f"estimado {_usd(valuation.low_usd)}–{_usd(valuation.high_usd)}"
    if match.usd_price < valuation.low_usd:
        return f"⬇ Por debajo del rango ({rng}): inusualmente barato, revisalo."
    if match.usd_price > valuation.high_usd:
        return f"⬆ Por encima del rango ({rng})."
    return f"Dentro del rango ({rng})."


def negotiation_line(listing, now=None):
    """What the price history says (Issue #235), as on the viewer's listing page: "" when it never moved."""
    from .price_history import price_points, price_signals

    s = price_signals(price_points(listing), now or timezone.now())
    if s is None or not s.cuts:
        return ""
    times = "1 vez" if s.cuts == 1 else f"{s.cuts} veces"
    when = ("hoy" if s.days_since_last_cut == 0 else "hace 1 día" if s.days_since_last_cut == 1
            else f"hace {s.days_since_last_cut} días")
    return f"Bajó {times} ({s.total_pct:+.1f}% desde el primer precio) · última baja {when}".replace(".", ",")


def message_for(match, headline, valuation=None, also_at=(), now=None):
    listing, obs = match.listing, match.observation
    price = _usd(match.usd_price) if match.usd_price is not None else "precio ?"
    approx = " (aprox.)" if match.converted else ""
    reserved = " · RESERVADA" if match.status == ListingStatus.RESERVED else ""
    parts = (headline, listing.property_type, listing.neighborhood, price + approx)
    title = " · ".join(p for p in parts if p) + reserved
    size = " · ".join(p for p in (
        listing.address_block,
        f"{floatformat(obs.match_m2, -1)} m²" if obs.match_m2 else "",
        f"{obs.rooms} amb." if obs.rooms else "") if p)
    per_m2 = f"{_usd(match.cost_per_m2)}/m²" if match.cost_per_m2 else ""
    if per_m2 and match.vs_area_pct is not None:
        per_m2 += f" · {match.vs_area_pct:+.0f}% vs. la zona"
    facts = " · ".join(p for p in (
        f"expensas ARS {floatformat(obs.expensas_ars, '0g')}" if obs.expensas_ars else "",
        "cochera" if obs.garage else "",
        "balcón" if obs.balcony else "",
        "a estrenar" if obs.a_estrenar else (f"{obs.age_years} años" if obs.age_years is not None else ""),
        "apto crédito" if obs.apto_credito else "") if p)
    lines = [size, per_m2, deal_line(match, valuation), negotiation_line(listing, now), facts,
             f"Coincide con: {', '.join(match.searches)}" if match.searches else "",
             f"{listing.site.name}" + (f" · también en {', '.join(also_at)}" if also_at else "")]
    return PushMessage(title=title, lines=lines, url=listing.canonical_url, app_url=_viewer_url(listing),
                       photo_url=getattr(obs, "main_photo_url", "") or "")


def _lead(matches):
    """The listing that speaks for a unit: the cheapest, then the earliest (as the viewer's card)."""
    return min(matches, key=lambda m: (m.usd_price is None, m.usd_price or 0, m.listing.first_seen, m.listing.pk))


def collect(reports, matches=None):
    """[(kind, key, Match, headline)] for this run's not-yet-pushed events, one per unit."""
    matches = all_matches() if matches is None else matches
    quiet = quiet_sites(reports)
    drops = price_drops_of(reports)
    w = settings.WATCHER
    by_unit = {}
    for m in matches:
        if m.dismissed or m.listing.site_id in quiet:
            continue
        by_unit.setdefault(unit_of(m.listing), []).append(m)
    events = []
    for unit, group in sorted(by_unit.items()):
        lead = _lead(group)
        if not Notification.objects.filter(kind=NEW, key=unit).exists():
            events.append((NEW, unit, lead, "NUEVA"))
            continue
        if not w.get("PUSH_PRICE_DROPS", True):
            continue
        cut = next((drops[m.listing.id] for m in sorted(group, key=lambda m: m.listing.pk)
                    if m.listing.id in drops and drops[m.listing.id].pct is not None
                    and -drops[m.listing.id].pct >= w.get("PUSH_MIN_DROP_PCT", 0)), None)
        if cut is not None:
            key = f"{unit}:{cut.new_price}"
            if not Notification.objects.filter(kind=DROP, key=key).exists():
                dropped = next(m for m in group if m.listing.id == cut.listing_id)
                events.append((DROP, key, dropped, f"BAJÓ {cut.pct:.0f}%"))
    return events


def _also_at(match, by_unit_sites):
    return sorted(by_unit_sites.get(unit_of(match.listing), set()) - {match.listing.site.name})


def _rank(event, estimates):
    """Best first: furthest below its estimate, then cheapest per m²."""
    _, _, m, _ = event
    v = estimates.get(m.listing.id)
    ref = (v.estimate_usd or v.low_usd) if v else None      # flags only: how far under the floor
    gap = float((m.usd_price - ref) / ref) if ref and m.usd_price else 0.0
    return (gap, float(m.cost_per_m2 or 1e12), m.listing.pk)


def _deliver(channels, msg):
    delivered = False
    for channel in channels:
        try:
            delivered = channel.send(msg) or delivered
        except Exception:  # a channel that is down must not break the run or the other channel
            continue
    return delivered


def run_push_alerts(reports, channels=None, now=None):
    """Push this run's new units and price cuts. Returns the number of events pushed."""
    channels = configured_channels() if channels is None else channels
    if not channels:
        return 0
    now = now or timezone.now()
    if in_quiet_hours(now, settings.WATCHER.get("PUSH_QUIET_HOURS", "")):
        return 0
    matches = all_matches()
    # As for the summary: a unit that left the searches (or the market) and comes back alerts again.
    Notification.objects.filter(kind=NEW).exclude(key__in={unit_of(m.listing) for m in matches}).delete()
    events = collect(reports, matches)
    sent = _heartbeat(channels, now)
    if not events:
        return sent
    estimates = shown_estimates()
    units = {unit_of(m.listing) for _, _, m, _ in events}
    by_unit_sites = {}
    for li in Listing.objects.filter(status__in=(ListingStatus.ACTIVE, ListingStatus.RESERVED),
                                     property__isnull=False).select_related("site"):
        if unit_of(li) in units:
            by_unit_sites.setdefault(unit_of(li), set()).add(li.site.name)
    events.sort(key=lambda e: _rank(e, estimates))
    cap = max(1, settings.WATCHER.get("PUSH_MAX_PER_RUN", 10))
    shown, rest = (events, []) if len(events) <= cap else (events[: cap - 1], events[cap - 1:])
    for kind, key, match, headline in shown:
        msg = message_for(match, headline, estimates.get(match.listing.id), _also_at(match, by_unit_sites), now)
        if _deliver(channels, msg):
            Notification.objects.get_or_create(kind=kind, key=key, defaults={"listing": match.listing})
            sent += 1
    if rest:
        more = PushMessage(title=f"Y {len(rest)} más en esta corrida",
                           lines=["Demasiadas para mandarlas una por una: abrí el visor para verlas."],
                           app_url=settings.WATCHER.get("WEB_URL", "") or settings.WATCHER["APP_URL"])
        if _deliver(channels, more):
            Notification.objects.bulk_create([Notification(kind=k, key=key, listing=m.listing)
                                              for k, key, m, _ in rest], ignore_conflicts=True)
            sent += len(rest)
    return sent


def _heartbeat(channels, now):
    """Once a local day (opt-in): "still running", so a silent phone means a stopped laptop."""
    if not settings.WATCHER.get("PUSH_HEARTBEAT"):
        return 0
    day = timezone.localtime(now).date().isoformat()
    if Notification.objects.filter(kind=HEARTBEAT, key=day).exists():
        return 0
    runs = WatchRun.objects.filter(started_at__gte=now - timedelta(days=1)).count()
    live = Listing.objects.filter(status__in=(ListingStatus.ACTIVE, ListingStatus.RESERVED)).count()
    msg = PushMessage(title="Property Watcher sigue andando",
                      lines=[f"{runs} corridas en las últimas 24 h · {live} publicaciones activas.",
                             "Si un día no llega este mensaje, la computadora no corrió."],
                      tags=("white_check_mark",))
    if _deliver(channels, msg):
        Notification.objects.create(kind=HEARTBEAT, key=day)
        return 1
    return 0
