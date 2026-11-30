"""Deterministic demo data for UI screenshots and design review.

Populates every page's interesting states: new / re-priced / reserved / seen /
ARS-converted matches, a paused site, a disabled site, pending duplicates and
roster candidates in each bucket. Never run this against the real database —
``seed_demo`` refuses unless ``PW_DB_PATH`` points somewhere else.
"""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.utils import timezone

from ..geo.places import update_all as update_places
from ..identity.resolve import resolve as resolve_identities
from ..models import (
    ConfigProposal,
    Currency,
    Listing,
    ListingStatus,
    ListingValuation,
    ManualRunRequest,
    Observation,
    Operation,
    Platform,
    RosterCandidate,
    SearchCriteria,
    Site,
    SiteHealth,
    SiteRun,
    SurfaceKind,
    ValuationRun,
    WatchRun,
)
from ..normalize import address_block_key, compute_cost_per_m2

DEMO_USER = "demo"
DEMO_PASSWORD = "demo"
FX_RATE = Decimal("1200")

# (site key, pub id, type, neighborhood, address, rooms, m2, currency,
#  price history oldest->newest, status, seen, days since first seen)
_LISTINGS = [
    ("hakim", "7001", "Departamento", "Villa Urquiza", "Av. Triunvirato 4521",
     2, "42", "USD", ["69000"], "active", False, 0),
    ("hakim", "7002", "Departamento", "Villa Urquiza", "Monroe al 5100",
     3, "61.5", "USD", ["84000", "82000", "82000", "78500"], "active", False, 12),
    ("hakim", "7003", "PH", "Villa Urquiza", "Bauness al 2300",
     3, "74", "USD", ["79000"], "reserved", False, 30),
    ("hakim", "7004", "Departamento", "Villa Urquiza", "Pedro Ignacio Rivera al 4800",
     1, "36", "USD", ["52000"], "active", True, 45),
    ("mandia", "m-311", "Departamento", "Villa Urquiza", "Av. Congreso al 4700",
     2, "48", "ARS", ["78000000"], "active", False, 3),
    ("mandia", "m-312", "Departamento", "Villa Urquiza", "Monroe al 5100",
     3, "62", "USD", ["78500"], "active", False, 5),
    ("mandia", "m-313", "Casa", "Villa Urquiza",
     "Avenida General Manuel Belgrano esquina Superí al 2900 (entrada por pasillo)",
     4, "110", "USD", ["145000"], "active", False, 8),  # outside price range
    ("elite", "e-90", "Departamento", "Coghlan", "Estomba al 2600",
     2, "50", "USD", ["71000"], "active", False, 2),  # outside neighborhoods
    ("elite", "e-91", "Departamento", "Villa Urquiza", "Olazábal al 4900",
     2, "44", "USD", ["64000", "60000"], "active", True, 20),
    # Elite took Estomba down 5 days ago and relisted it as e-90 (Issue #232): the card says
    # "relisted" and counts the days from this first listing.
    ("elite", "e-80", "Departamento", "Coghlan", "Estomba al 2600",
     2, "50", "USD", ["74000", "71000"], "delisted", False, 60),
    # The same flat as Hakim's 7001 (Issue #232): linked automatically, shown as one card.
    ("elite", "e-93", "Departamento", "Villa Urquiza", "Triunvirato 4521",
     2, "42", "USD", ["69500"], "active", False, 1),
    # No neighborhood (as on the Antar/Bercovich/Cohen sites): never matches a neighborhood
    # filter, so it only shows on the All listings page (Issue #137).
    ("elite", "e-92", "Departamento", "", "Cabildo al 3200",
     2, "55", "USD", ["88000"], "active", False, 4),
]


def create_demo_user():
    User = get_user_model()
    if not User.objects.filter(username=DEMO_USER).exists():
        User.objects.create_superuser(DEMO_USER, "demo@example.invalid", DEMO_PASSWORD)


def build_demo_data():
    """Create the demo dataset. Assumes an empty, migrated database."""
    # Anchored to the start of the hour so two captures taken close together
    # (screenshot_ui --compare) render identical timestamps.
    now = timezone.now().replace(minute=0, second=0, microsecond=0)
    create_demo_user()

    sites = {
        "hakim": Site.objects.create(
            name="Hakim Propiedades", base_url="https://www.hakimprop.com.ar",
            platform=Platform.TOKKO),
        "mandia": Site.objects.create(
            name="Mandia Propiedades", base_url="https://mandiapropiedades.com",
            platform=Platform.PIXEL, site_config={"user_id": "600"}),
        "elite": Site.objects.create(
            name="Elite Propiedades", base_url="https://elitepropiedades.com.ar",
            platform=Platform.REALHOMES),
        "bonillo": Site.objects.create(
            name="Bonillo Negocios Inmobiliarios", base_url="https://bonillo.com.ar",
            platform=Platform.XINTEL, enabled=False),
    }
    SiteHealth.objects.create(site=sites["hakim"], last_run_at=now - timedelta(hours=2),
                              last_success_at=now - timedelta(hours=2))
    SiteHealth.objects.create(site=sites["mandia"], last_run_at=now - timedelta(hours=2),
                              last_success_at=now - timedelta(hours=2))
    SiteHealth.objects.create(
        site=sites["elite"], last_run_at=now - timedelta(hours=2),
        last_success_at=now - timedelta(days=3), parse_anomaly=True, paused=True,
        expected_fields_present=False,
        note=("quality metrics: 21/24 valid, duplicates=0, coverage price/area/location/type="
              "100%/100%/100%/88%, HTTP errors=0%, retries=0%, duration=4.2s | quality failed: "
              "3/24 listings violate the normalized item contract (limit 10%); sample publication "
              "IDs: 2525 (missing property_type), 2531 (missing property_type)"))
    SiteHealth.objects.create(
        site=sites["bonillo"], last_run_at=now - timedelta(hours=2), parse_anomaly=True, paused=True,
        note="quality failed: robots.txt RobotsDisallowed for /venta/")
    # The repair step (services/config_repair) already found a replacement
    # config for the paused site: the Matches banner offers Apply / Dismiss.
    ConfigProposal.objects.create(
        site=sites["elite"], spec={"card_selector": "div.property-card", "fields": {}, "synthesized": True},
        listings=23, with_price=23, known=24, found_again=22, complete=True,
        page_url="https://elitepropiedades.com.ar/venta/")

    _demo_market(now)
    _demo_fx(now)

    SearchCriteria.objects.create(
        name="Villa Urquiza — venta USD 45–80k", neighborhoods=["Villa Urquiza"],
        operation_type=Operation.SALE, price_currency=Currency.USD,
        price_min=45000, price_max=80000, m2_min=35)
    SearchCriteria.objects.create(
        name="2+ rooms up to USD 75k", neighborhoods=["Villa Urquiza", "Coghlan"],
        operation_type=Operation.SALE, price_currency=Currency.USD, price_max=75000, rooms_min=2)
    SearchCriteria.objects.create(name="Rentals in Belgrano", enabled=False,
                                  operation_type=Operation.RENT, neighborhoods=["Belgrano"])

    listings = {}
    for (site_key, pub_id, ptype, hood, address, rooms, m2, currency, prices,
         status, seen, age_days) in _LISTINGS:
        site = sites[site_key]
        first_seen = now - timedelta(days=age_days, hours=1)
        listing = Listing.objects.create(
            site=site, publication_id=pub_id,
            canonical_url=f"{site.base_url}/p/{pub_id}",
            operation_type=Operation.SALE, property_type=ptype, neighborhood=hood,
            neighborhood_published=hood, neighborhood_source="published" if hood else "",
            address_block=address, address_block_key=address_block_key(address),
            source_agency=site.name, first_seen=first_seen, last_seen=now,
            status=ListingStatus(status), seen=seen,
            triage_updated_at=first_seen + timedelta(hours=1) if seen else None,
            latest_price=Decimal(prices[-1]), latest_currency=currency)
        if pub_id == "m-312":
            # Mandia published no barrio here; it was inferred from the other listings on the
            # block (Issue #224), and the viewer says so.
            listing.neighborhood_published, listing.neighborhood_source = "", "inferred"
            listing.save(update_fields=["neighborhood_published", "neighborhood_source"])
        for i, price in enumerate(prices):
            native = Decimal(price)
            usd = native / FX_RATE if currency == Currency.ARS else None
            usd_price = usd if usd is not None else native
            observation = Observation.objects.create(
                listing=listing, native_price=native, native_currency=currency,
                covered_m2=Decimal(m2), surface_kind=SurfaceKind.COVERED, rooms=rooms,
                usd_equivalent=usd.quantize(Decimal("0.01")) if usd is not None else None,
                fx_rate=FX_RATE if usd is not None else None,
                fx_rate_source="dolarapi blue" if usd is not None else "",
                converted=usd is not None,
                cost_per_m2=compute_cost_per_m2(usd_price, Decimal(m2)),
                # Older observations first; the newest one lands "now".
                scraped_at=first_seen + (now - first_seen) * (i / max(len(prices) - 1, 1))
                if len(prices) > 1 else first_seen)
            if pub_id == "7002" and i == len(prices) - 1:
                observation.expensas_ars = Decimal("125000.50")
                observation.age_years = 12
                observation.a_estrenar = False
                observation.garage = False
                observation.balcony = True
                observation.terrace = None
                observation.floor = "5"
                observation.disposition = "rear"
                observation.orientation = "NE"
                observation.apto_credito = True
                observation.amenities = ["elevator", "sum"]
                observation.bathrooms = 1
                observation.covered_m2 = Decimal("61.50")
                observation.total_m2 = Decimal("67")
                observation.attribute_sources = {
                    "expensas_ars": "structured", "garage": "description",
                    "balcony": "structured", "apto_credito": "description",
                    "orientation": "structured", "amenities": "structured",
                }
                observation.save()
        listings[pub_id] = listing

    # Triage states: one dismissed listing, one with a private note.
    Listing.objects.filter(pk=listings["7004"].pk).update(
        dismissed_at=now - timedelta(days=2), triage_updated_at=now - timedelta(days=2))
    Listing.objects.filter(pk=listings["7001"].pk).update(
        note="Visit Saturday 11:00 — ask about expensas and the terrace permit.",
        triage_updated_at=now - timedelta(days=1))

    _demo_runs(sites, now)

    # A valuation run that passed its gate (Issue #233): one asking price inside the estimated
    # range, one above it and one below (the "unusually cheap, check it" state).
    run = ValuationRun.objects.create(rows=812, passed=True, metrics={
        "n": 648, "mape": 0.142, "median_ape": 0.11, "coverage": 0.79, "median_width": 0.41, "folds": []})
    for pub_id, (estimate, low, high) in {"7001": (70000, 62000, 79000), "7002": (66000, 58000, 74000),
                                          "e-91": (76000, 67000, 86000)}.items():
        ListingValuation.objects.create(listing=listings[pub_id], run=run, estimate_usd=estimate,
                                        low_usd=low, high_usd=high)

    # Two located listings with their nearest places (Issue #236): Plaza Italia and Villa Urquiza.
    Listing.objects.filter(pk=listings["7002"].pk).update(lat=-34.5829, lon=-58.4204)
    Listing.objects.filter(pk=listings["7001"].pk).update(lat=-34.5731, lon=-58.4887)
    update_places()

    Listing.objects.filter(pk=listings["e-80"].pk).update(last_seen=now - timedelta(days=5))
    # The identity model scores every cross-site pair (Issue #232): Monroe al 5100 on Hakim and
    # Mandia lands in the review queue, as it would in a real run.
    resolve_identities()

    RosterCandidate.objects.create(
        url="https://www.inmobiliaria-ejemplo.com.ar", platform="tokko",
        status=RosterCandidate.Status.NEEDS_REVIEW,
        reason="Tokko detected but only 3 listings enumerated; may be a partial catalog.",
        listing_count=3, complete=False, sample_neighborhoods=["Villa Urquiza", "Belgrano"])
    RosterCandidate.objects.create(
        url="https://propiedades-norte.com.ar", platform="",
        status=RosterCandidate.Status.NEEDS_REVIEW,
        reason="No known platform; listings rendered client-side.",
        listing_count=None, complete=None)
    RosterCandidate.objects.create(
        url="https://www.otra-agencia.com.ar", platform="pixel",
        status=RosterCandidate.Status.REJECTED,
        reason="Only rentals; no sale listings.", decided_at=now - timedelta(days=1))
    RosterCandidate.objects.create(
        url="https://bonillo.com.ar", platform="xintel",
        status=RosterCandidate.Status.APPROVED, site=sites["bonillo"],
        reason="Onboarded as Xintel site.", decided_at=now - timedelta(days=4))


def _demo_quality(key, seen, started, now):
    """Per-run quality metrics as ingest records them; Hakim's surface coverage falls in its last day."""
    if seen == 0:
        return {}
    recent = now - started < timedelta(days=1)
    area = 0.45 if key == "hakim" and recent else 0.9
    return {"listing_count": seen, "valid_count": seen, "price_coverage": 1.0, "area_coverage": area,
            "location_coverage": 1.0, "type_coverage": 1.0}


def _demo_market(now):
    """Five weeks of the market index (Issue #234) for three barrios: a falling median, a rising one,
    and one under the 10-unit minimum (no median, no change). Demo numbers, not the real market."""
    from ..market.index import week_ends
    from ..models import MarketIndex

    series = {"Villa Urquiza": (42, [2710, 2690, 2680, 2650, 2620], 0.31, 74),
              "Coghlan": (18, [2950, 2960, 2990, 3010, 3040], 0.17, 58),
              "Saavedra": (7, [None] * 5, None, None)}
    for i, end in enumerate(week_ends(5, now)):
        for barrio, (active, medians, cuts, dom) in series.items():
            med = medians[i]
            MarketIndex.objects.create(
                week_end=end, barrio=barrio, kind="", active=active + i if med else active, usd_m2_median=med,
                usd_m2_p25=med * 0.88 if med else None, usd_m2_p75=med * 1.12 if med else None,
                new=2 + i % 3, removed=1 + i % 2, cut_share=cuts, dom_median_days=dom)


def _demo_fx(now):
    """Today's MEP and official quotes and the UVA (Issue #237): the cost card shows pesos from the MEP one and
    counts the loan in UVA."""
    from ..models import FxDaily, UvaDaily

    FxDaily.objects.create(date=now.date(), kind="mep", buy=1215, sell=1235, source="demo")
    FxDaily.objects.create(date=now.date(), kind="oficial", buy=995, sell=1035, source="demo")
    UvaDaily.objects.create(date=now.date(), value=1632.65, source="demo")


def _demo_runs(sites, now):
    """Recent finished runs plus an active manual run with partial progress."""
    specs = [
        (now - timedelta(hours=26), WatchRun.Trigger.SCHEDULED, "", [
            ("hakim", SiteRun.Outcome.OK, 70, 1, 0), ("mandia", SiteRun.Outcome.OK, 48, 2, 1),
            ("elite", SiteRun.Outcome.OK, 24, 0, 1)]),
        (now - timedelta(hours=5), WatchRun.Trigger.MANUAL, "Mandia", [
            ("mandia", SiteRun.Outcome.OK, 48, 0, 0)]),
        (now - timedelta(hours=2), WatchRun.Trigger.SCHEDULED, "", [
            ("hakim", SiteRun.Outcome.OK, 71, 1, 1), ("mandia", SiteRun.Outcome.OK, 49, 1, 0),
            ("elite", SiteRun.Outcome.ANOMALY, 0, 0, 0)]),
    ]
    # Hakim's daily history (Issue #225): steady numbers, then its recent runs read the surface on
    # far fewer cards, so the Sites page flags it "degraded" and its health page explains why.
    for day in range(10, 2, -1):
        specs.insert(0, (now - timedelta(days=day), WatchRun.Trigger.SCHEDULED, "Hakim", [
            ("hakim", SiteRun.Outcome.OK, 70 + day % 3, 0, 0)]))
    for started, trigger, site_filter, rows in specs:
        run = WatchRun.objects.create(
            started_at=started, finished_at=started + timedelta(seconds=41 * len(rows)),
            trigger=trigger, site_filter=site_filter, fx_rate=FX_RATE, fx_source="dolarapi blue",
            status=(WatchRun.Status.PARTIAL if any(o != SiteRun.Outcome.OK for _, o, *_ in rows)
                    else WatchRun.Status.OK),
            match_alerts_sent=sum(new for *_, new, _ in rows))
        for key, outcome, seen, new, changes in rows:
            SiteRun.objects.create(
                run=run, site=sites[key], site_name=sites[key].name, outcome=outcome,
                pages_fetched=0 if outcome == SiteRun.Outcome.ANOMALY else 3, seen=seen,
                new_count=new, price_changes=changes, quality_metrics=_demo_quality(key, seen, started, now),
                note=("0 of 24 cards had a price — selector drift?"
                      if outcome == SiteRun.Outcome.ANOMALY else ""))

    started = now - timedelta(minutes=2)
    active_run = WatchRun.objects.create(
        started_at=started, trigger=WatchRun.Trigger.MANUAL,
        status=WatchRun.Status.RUNNING, sites_total=3, current_site=sites["elite"].name,
        current_site_started_at=now - timedelta(seconds=35),
    )
    for key, seen, new_count, price_changes in (
        ("hakim", 71, 1, 1), ("mandia", 49, 1, 0),
    ):
        SiteRun.objects.create(
            run=active_run, site=sites[key], site_name=sites[key].name,
            outcome=SiteRun.Outcome.OK, pages_fetched=3, seen=seen,
            new_count=new_count, price_changes=price_changes,
            quality_metrics=_demo_quality(key, seen, started, now),
        )
    ManualRunRequest.objects.create(
        status=ManualRunRequest.Status.RUNNING,
        requested_at=started, started_at=started, watch_run=active_run,
    )
