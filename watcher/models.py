"""Data model for the Property Listing Watcher.

Change tracking is explicit (kickstart §5): a ``Listing`` is the stable identity
of a property *as published on one site*, and each scrape appends an
``Observation`` so price changes and delistings can be derived from history.
The native price is never overwritten; ARS values are converted-and-flagged.
"""
from django.db import models
from django.utils import timezone


class Platform(models.TextChoices):
    TOKKO = "tokko", "Tokko Broker"
    PIXEL = "pixel", "Pixel Inmobiliario"
    REALHOMES = "realhomes", "WordPress + RealHomes"
    HOUZEZ = "houzez", "WordPress + Houzez"
    WORDPRESS = "wordpress", "WordPress (real estate)"
    XINTEL = "xintel", "Xintel"
    OTHER = "other", "Other / custom"


class Operation(models.TextChoices):
    SALE = "sale", "Venta"
    RENT = "rent", "Alquiler"


class ListingStatus(models.TextChoices):
    ACTIVE = "active", "Active"
    RESERVED = "reserved", "Reserved"  # present but reserved (may fall through)
    DELISTED = "delisted", "Delisted / sold / gone"


class Currency(models.TextChoices):
    USD = "USD", "USD"
    ARS = "ARS", "ARS"


class SurfaceKind(models.TextChoices):
    """Which surface ``match_m2`` came from — kinds are not interchangeable."""

    TOTAL = "total", "Total built"
    COVERED = "covered", "Covered"
    LAND = "land", "Land"
    UNKNOWN = "unknown", "Unknown"


class Site(models.Model):
    """A watched agency website (one platform, possibly many agencies)."""

    name = models.CharField(max_length=200)
    base_url = models.URLField()
    platform = models.CharField(
        max_length=20, choices=Platform.choices, default=Platform.OTHER
    )
    enabled = models.BooleanField(default=True)

    # Politeness override; falls back to settings.WATCHER["REQUEST_DELAY_SECONDS"].
    request_delay_seconds = models.FloatField(null=True, blank=True)

    # Opt-in only: set ONLY if the agency itself shares its key. Never harvested.
    tokko_api_key = models.CharField(max_length=200, blank=True)

    # Selectors / enumeration strategy for the future GenericConfigAdapter.
    site_config = models.JSONField(default=dict, blank=True)

    # robots.txt cache (see fetch/robots.py).
    robots_checked_at = models.DateTimeField(null=True, blank=True)
    robots_body = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name

    @property
    def delay_seconds(self):
        from django.conf import settings

        if self.request_delay_seconds is not None:
            return self.request_delay_seconds
        return settings.WATCHER["REQUEST_DELAY_SECONDS"]


class Property(models.Model):
    """One physical unit, however many sites publish it (Issue #232).

    Listings are grouped into a Property by ``watcher.identity.resolve``: a
    Fellegi-Sunter score above the auto-link threshold, or the owner's
    "confirmed duplicate". Ids are kept stable across re-runs.
    """

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "properties"

    def __str__(self):
        return f"property {self.pk}"


class Listing(models.Model):
    """Stable identity of a property as published on one site."""

    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="listings")
    publication_id = models.CharField(
        max_length=64, help_text="Numeric id from the /p/{ID} URL, not the ref code."
    )
    canonical_url = models.URLField(max_length=500)

    operation_type = models.CharField(max_length=10, choices=Operation.choices)
    # The shared vocabulary (normalize.canonical_property_type); the site's own words are kept beside it.
    property_type = models.CharField(max_length=60, blank=True)
    property_type_published = models.CharField(
        max_length=120, blank=True, help_text="The property type as the site published it.")
    # The barrio used everywhere (matching, area medians, the viewer): the official name when the
    # published text names a CABA barrio, else the published text, else one inferred from other
    # listings on the same street block (Issue #224; ``neighborhood_source`` says which).
    neighborhood = models.CharField(max_length=120, blank=True)
    neighborhood_published = models.CharField(
        max_length=120, blank=True, help_text="The neighborhood as the site published it.")
    neighborhood_source = models.CharField(
        max_length=10, blank=True, choices=[("published", "published"), ("inferred", "inferred")],
        help_text="published = from the listing itself; inferred = from other listings on the "
                  "same street block (watcher.geo.gazetteer); empty = unknown.")
    address_block = models.CharField(max_length=200, blank=True)
    # Where the address is (Issue #224), from the Georef geocoder via the Geocode cache: only set
    # when the match was unambiguous and agrees with the published barrio. Null = unknown.
    lat = models.FloatField(null=True, blank=True)
    lon = models.FloatField(null=True, blank=True)
    # Canonical, cross-platform key for the address block (accent-folded,
    # de-abbreviated street + block-rounded number) used for dedup matching.
    address_block_key = models.CharField(max_length=200, blank=True)

    # Pixel shared-listings network: the agency actually publishing the listing
    # (defaults to the site owner when not otherwise shown).
    source_agency = models.CharField(max_length=200, blank=True)

    # The physical unit this listing publishes (Issue #232); set by identity resolution.
    property = models.ForeignKey(
        Property, null=True, blank=True, on_delete=models.SET_NULL, related_name="listings"
    )

    first_seen = models.DateTimeField(default=timezone.now)
    last_seen = models.DateTimeField(default=timezone.now)
    status = models.CharField(
        max_length=10, choices=ListingStatus.choices, default=ListingStatus.ACTIVE,
        help_text="active = available; reserved = held by the agency (can fall "
                  "through, still shown in matches); delisted = sold or gone.",
    )
    consecutive_misses = models.PositiveIntegerField(
        default=0, help_text="Consecutive successful runs this listing was missing; "
                             "delisted once it reaches the threshold (default 3)."
    )
    # User-review flag (Prompt #20): the user has looked at this listing. Purely
    # a UI convenience — auto-cleared when a genuine price change is detected
    # (see services/ingest), since a re-priced listing is worth a fresh look.
    seen = models.BooleanField(default=False)
    # Triage: "not interested" hides the listing from Matches (reversible). A
    # later price *drop* restores it (see services/ingest) -- a cheaper price
    # can change the user's mind; a rise or an unchanged re-scrape never does.
    dismissed_at = models.DateTimeField(null=True, blank=True)
    # Private free-text note (e.g. "called agent, no balcony").
    note = models.TextField(blank=True)
    # When seen / dismissed_at / note last changed (here or in the web viewer);
    # cloud sync keeps whichever side changed most recently.
    triage_updated_at = models.DateTimeField(null=True, blank=True)

    # Convenience cache of the latest observation's native price.
    latest_price = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    latest_currency = models.CharField(
        max_length=3, choices=Currency.choices, blank=True
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site", "publication_id"],
                name="unique_publication_per_site",
            )
        ]
        indexes = [models.Index(fields=["site", "status"])]

    def __str__(self):
        return f"{self.property_type} {self.address_block} ({self.publication_id})"


class Observation(models.Model):
    """One scrape of one listing — the unit that enables change detection."""

    listing = models.ForeignKey(
        Listing, on_delete=models.CASCADE, related_name="observations"
    )
    scraped_at = models.DateTimeField(default=timezone.now)

    # Native price exactly as published — NEVER overwritten. Diffs run on this.
    native_price = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    native_currency = models.CharField(
        max_length=3, choices=Currency.choices, blank=True
    )

    covered_m2 = models.DecimalField(
        max_digits=9, decimal_places=2, null=True, blank=True
    )
    total_m2 = models.DecimalField(
        max_digits=9, decimal_places=2, null=True, blank=True
    )
    # Which surface match_m2 reflects (the card exposes one kind), so the basis
    # is explicit in the UI and comparable for cross-site dedup.
    surface_kind = models.CharField(
        max_length=10, choices=SurfaceKind.choices, blank=True,
        help_text="Which surface the m² figure represents: total built, covered, "
                  "or land. Sites expose different bases, so it is shown explicitly.",
    )
    rooms = models.PositiveIntegerField(null=True, blank=True)

    # Facts parsed from the existing listing payload. Every value belongs to
    # the observation that saw it; missing values are distinct from explicit
    # false/zero. Descriptions and downloaded images are never stored.
    expensas_ars = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    age_years = models.PositiveSmallIntegerField(null=True, blank=True)
    a_estrenar = models.BooleanField(null=True, blank=True)
    garage = models.BooleanField(null=True, blank=True)
    balcony = models.BooleanField(null=True, blank=True)
    terrace = models.BooleanField(null=True, blank=True)
    floor = models.CharField(max_length=12, blank=True)
    disposition = models.CharField(
        max_length=10, blank=True,
        choices=[("front", "Front"), ("rear", "Rear"),
                 ("interior", "Interior"), ("side", "Side")],
    )
    orientation = models.CharField(
        max_length=2, blank=True,
        choices=[(code, code) for code in ("N", "NE", "E", "SE", "S", "SW", "W", "NW")],
    )
    apto_credito = models.BooleanField(null=True, blank=True)
    amenities = models.JSONField(null=True, blank=True, default=None)
    bathrooms = models.PositiveSmallIntegerField(null=True, blank=True)
    main_photo_url = models.URLField(max_length=1000, blank=True)
    attribute_sources = models.JSONField(default=dict, blank=True)

    # USD per m² of whichever surface match_m2 reflects (Prompt #10b). Stored
    # at ingest time so historical trends can be queried without recomputing;
    # the matches view derives its own copy at render time regardless (see
    # normalize.compute_cost_per_m2 -- the single source of truth for the
    # formula). Null whenever usd_price or match_m2 is missing/non-positive.
    cost_per_m2 = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )

    # Derived fields (ARS listings only): convert-and-flag.
    usd_equivalent = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    fx_rate = models.DecimalField(
        max_digits=12, decimal_places=4, null=True, blank=True
    )
    fx_rate_source = models.CharField(max_length=80, blank=True)
    fx_rate_date = models.DateField(null=True, blank=True)
    converted = models.BooleanField(default=False)

    class Meta:
        # "-id" is a tie-breaker: two Observation.objects.create() calls in
        # quick succession (e.g. back-to-back in a test) can land on an
        # identical scraped_at timestamp, making "newest first" ambiguous
        # without a secondary key -- Prompt #10 Part B.
        ordering = ["-scraped_at", "-id"]
        indexes = [models.Index(fields=["listing", "-scraped_at"])]

    def __str__(self):
        return f"{self.listing_id} @ {self.scraped_at:%Y-%m-%d %H:%M}"

    @property
    def usd_price(self):
        """Best-available USD figure for filtering: native USD, else converted."""
        if self.native_currency == Currency.USD:
            return self.native_price
        return self.usd_equivalent

    @property
    def match_m2(self):
        """Surface used for the covered-m2 criterion (covered, else total built)."""
        return self.covered_m2 if self.covered_m2 is not None else self.total_m2


class ListingEvent(models.Model):
    """One fact in a listing's life, appended once and never edited (Issue #244).

    ``Observation`` keeps every scrape; this log keeps what *changed* between them so "how long has it been up, how
    many cuts, was it relisted" is a read, not a recomputation. Written by ``services/lifecycle`` during ingest and
    backfilled from observations by ``rebuild_listing_events`` (status history cannot be rebuilt: it starts when the
    log does). ``old``/``new`` are text so one table fits every kind."""

    class Kind(models.TextChoices):
        FIRST_SEEN = "first_seen", "First seen"
        PRICE_CUT = "price_cut", "Price cut"
        PRICE_RAISE = "price_raise", "Price raise"
        STATUS = "status", "Status change"
        RELISTED = "relisted", "Back on the market"
        ATTRIBUTE = "attribute", "Attribute changed"

    listing = models.ForeignKey(Listing, on_delete=models.CASCADE, related_name="events")
    at = models.DateTimeField(default=timezone.now)
    kind = models.CharField(max_length=12, choices=Kind.choices)
    field = models.CharField(max_length=24, blank=True, help_text="Which attribute, for status/attribute events.")
    old = models.CharField(max_length=60, blank=True)
    new = models.CharField(max_length=60, blank=True)
    currency = models.CharField(max_length=3, blank=True, help_text="For price events.")
    pct = models.FloatField(null=True, blank=True, help_text="Price events: the move as a percentage.")

    class Meta:
        ordering = ["at", "id"]
        indexes = [models.Index(fields=["listing", "at"])]

    def __str__(self):
        return f"{self.listing_id} {self.kind} {self.field} {self.old}->{self.new}"


class ListingPlaces(models.Model):
    """The nearest subte / train / metrobús and park of a located listing (Issue #236), in straight-line meters.

    Computed offline from the open data in ``watcher/geo/data`` (``geo.places``); ``lat``/``lon`` record the point
    used, so a re-geocoded listing is recomputed and an unchanged one is not. A mode with nothing within 5 km is
    null."""

    listing = models.OneToOneField(Listing, on_delete=models.CASCADE, related_name="places")
    lat = models.FloatField()
    lon = models.FloatField()
    subte_m = models.PositiveIntegerField(null=True, blank=True)
    subte_name = models.CharField(max_length=120, blank=True)
    tren_m = models.PositiveIntegerField(null=True, blank=True)
    tren_name = models.CharField(max_length=120, blank=True)
    metrobus_m = models.PositiveIntegerField(null=True, blank=True)
    park_m = models.PositiveIntegerField(null=True, blank=True)
    park_name = models.CharField(max_length=160, blank=True)
    park_ha = models.FloatField(null=True, blank=True)

    def __str__(self):
        return f"places[{self.listing_id}]"


class DuplicateFlag(models.Model):
    """A scored pair of listings that may publish the same unit (Issue #232).

    ``pending`` pairs wait for the owner. ``auto`` pairs scored above the auto-link
    threshold and were linked without review; the owner can still reject them, and a
    human ``rejected`` is a cannot-link the model never overrides (as ``confirmed``
    is a must-link).
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending review"
        AUTO = "auto", "Linked automatically"
        CONFIRMED = "confirmed", "Confirmed duplicate"
        REJECTED = "rejected", "Not a duplicate"

    class DecidedBy(models.TextChoices):
        HUMAN = "human", "Owner"
        MODEL = "model", "Model"

    listing_a = models.ForeignKey(
        Listing, on_delete=models.CASCADE, related_name="dup_flags_a"
    )
    listing_b = models.ForeignKey(
        Listing, on_delete=models.CASCADE, related_name="dup_flags_b"
    )
    match_reason = models.TextField(blank=True)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDING,
        help_text="pending = needs your review; confirmed = same property listed on "
                  "both sites; rejected = not actually a duplicate. Set this after "
                  "comparing the two listings via their source links.",
    )
    user_decision_at = models.DateTimeField(null=True, blank=True)
    # Who set a confirmed/rejected status: only the owner's decisions constrain the model.
    decided_by = models.CharField(max_length=5, choices=DecidedBy.choices, blank=True)
    # Match probability and its per-feature explanation (see watcher.identity.model.score).
    score = models.FloatField(null=True, blank=True)
    explanation = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["listing_a", "listing_b"], name="unique_dup_pair"
            )
        ]

    def __str__(self):
        return f"dup {self.listing_a_id}~{self.listing_b_id} ({self.status})"


class SearchCriteria(models.Model):
    """User search filter (editable in admin)."""

    name = models.CharField(max_length=120, default="My search")
    enabled = models.BooleanField(default=True)

    # Canonical neighborhood names (normalized); empty = any.
    neighborhoods = models.JSONField(default=list, blank=True)
    operation_type = models.CharField(
        max_length=10, choices=Operation.choices, default=Operation.SALE
    )
    price_currency = models.CharField(
        max_length=3, choices=Currency.choices, default=Currency.USD
    )
    price_min = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    price_max = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    m2_min = models.DecimalField(max_digits=9, decimal_places=2, null=True, blank=True)
    m2_max = models.DecimalField(max_digits=9, decimal_places=2, null=True, blank=True)
    property_types = models.JSONField(default=list, blank=True)  # empty = any; "-word" excludes (Issue #143)
    rooms_min = models.PositiveIntegerField(null=True, blank=True)
    rooms_max = models.PositiveIntegerField(null=True, blank=True)

    # Conflict rule for the two-way sync with the web viewer (Issue #110): the newer edit wins.
    updated_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        verbose_name_plural = "Search criteria"

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        # Every local edit is stamped; the cloud sync applies web edits with queryset.update()
        # so it can keep the web's own timestamp.
        self.updated_at = timezone.now()
        fields = kwargs.get("update_fields")
        if fields is not None:
            kwargs["update_fields"] = {*fields, "updated_at"}
        super().save(*args, **kwargs)


class SiteHealth(models.Model):
    """Per-site health signal driving breakage detection (kickstart §6)."""

    site = models.OneToOneField(
        Site, on_delete=models.CASCADE, related_name="health"
    )
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    expected_fields_present = models.BooleanField(default=True)
    parse_anomaly = models.BooleanField(default=False)
    paused = models.BooleanField(default=False)
    note = models.TextField(blank=True)
    repair_checked_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Last time a replacement config was looked for while paused (services/config_repair).",
    )
    probation_runs_left = models.PositiveSmallIntegerField(
        default=0,
        help_text=("Auto-enabled sites are re-checked against the quality gates on their first runs "
                   "(services/site_quality); a failure pauses the site, and alerts for its matches "
                   "wait until this reaches 0 (Issue #108)."),
    )

    def __str__(self):
        state = "paused" if self.paused else "ok"
        return f"health[{self.site_id}] {state}"


class SiteCompliance(models.Model):
    """What we decided and know about crawling one site (Issue #251): the compliance register row.

    The robots.txt decision and date live on ``Site`` (``robots_body`` / ``robots_checked_at``); this adds what a
    person writes down: the terms-of-use reading, who to contact, when it was last reviewed, and a takedown."""

    site = models.OneToOneField(Site, on_delete=models.CASCADE, related_name="compliance")
    terms_notes = models.TextField(blank=True, help_text="What the site's terms of use say about automated access.")
    takedown_contact = models.CharField(max_length=200, blank=True, help_text="Who at the agency to contact.")
    last_reviewed_at = models.DateTimeField(null=True, blank=True)
    takedown_at = models.DateTimeField(
        null=True, blank=True, help_text="Set when everything from this site was purged.")
    takedown_reason = models.TextField(blank=True)

    def __str__(self):
        return f"compliance[{self.site_id}]"


class SiteDrift(models.Model):
    """Has the site's catalog page changed shape? (Issue #250.)

    ``baseline_shape`` is the structural fingerprint (``fetch/shape.py``) of the first catalog page of the last
    healthy run. A run whose page is too different raises ``flagged`` *before* a parser fails; the flag clears when
    the structure comes back, or once the new structure has produced ``ADOPT_AFTER`` clean runs in a row (then it
    becomes the baseline)."""

    site = models.OneToOneField(Site, on_delete=models.CASCADE, related_name="drift")
    baseline_shape = models.JSONField(default=list, blank=True)
    baseline_at = models.DateTimeField(null=True, blank=True)
    candidate_shape = models.JSONField(default=list, blank=True)
    candidate_runs = models.PositiveSmallIntegerField(default=0)
    similarity = models.FloatField(null=True, blank=True)
    flagged = models.BooleanField(default=False)
    flagged_at = models.DateTimeField(null=True, blank=True)
    reason = models.TextField(blank=True)

    def __str__(self):
        return f"drift[{self.site_id}] {'FLAGGED' if self.flagged else 'ok'}"


class SiteConfig(models.Model):
    """How to read a non-platform (or preset) site, for GenericConfigAdapter.

    Produced once per site by the onboarding "ladder" (structured data ->
    preset -> wrapper induction -> local LLM), human-reviewed, then used
    deterministically at runtime. The LLM is never invoked during crawls.
    """

    class SourceType(models.TextChoices):
        STRUCTURED = "structured", "Structured data (REST/JSON-LD/sitemap)"
        SELECTORS = "selectors", "CSS/XPath selectors"

    class Origin(models.TextChoices):
        PRESET = "preset", "Platform preset"
        INDUCED = "induced", "Wrapper induction (from example)"
        LLM = "llm", "Local LLM proposal"
        MANUAL = "manual", "Hand-authored"

    site = models.OneToOneField(
        Site, on_delete=models.CASCADE, related_name="config"
    )
    source_type = models.CharField(
        max_length=12, choices=SourceType.choices, default=SourceType.SELECTORS
    )
    selector_origin = models.CharField(
        max_length=10, choices=Origin.choices, default=Origin.PRESET
    )
    # The enumeration strategy + per-field extraction rules (see GenericConfigAdapter).
    spec = models.JSONField(default=dict)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"config[{self.site_id}] {self.source_type}/{self.selector_origin}"


class RosterCandidate(models.Model):
    """A public-roster URL that has been triaged but is not (yet) a Site.

    Brings the Prompt #18/#23 sweep triage into the app: an approved candidate
    becomes an enabled Site (and is linked here for the record); a rejected one
    keeps its reason visible in-app; a needs-review one waits for a human
    Approve/Reject on the /candidates/ page. Approvals are never automatic for
    the needs-review bucket (human-in-the-loop, like DuplicateFlag).
    """

    class Status(models.TextChoices):
        APPROVED = "approved", "Approved (onboarded)"
        REJECTED = "rejected", "Rejected"
        NEEDS_REVIEW = "needs_review", "Needs review"

    url = models.URLField(max_length=500, unique=True, help_text="Normalized homepage URL.")
    platform = models.CharField(max_length=20, blank=True, help_text="Detected platform, if any.")
    status = models.CharField(max_length=12, choices=Status.choices)
    reason = models.TextField(
        blank=True,
        help_text="Why this bucket: the disqualifier (rejected), the ambiguity "
                  "(needs review), or the approval note.",
    )
    listing_count = models.PositiveIntegerField(null=True, blank=True)
    complete = models.BooleanField(null=True, blank=True)
    sample_neighborhoods = models.JSONField(default=list, blank=True)
    # Set when a candidate is approved and onboarded as a Site.
    site = models.ForeignKey(
        Site, on_delete=models.SET_NULL, null=True, blank=True, related_name="roster_candidate"
    )
    logged_to_github = models.BooleanField(
        default=False, help_text="Rejection appended to the public triage log (Issue #20)."
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    decided_at = models.DateTimeField(
        null=True, blank=True, help_text="When a human approved/rejected it in-app."
    )
    # What the automatic sweep needs to space its re-checks (services/roster_sweep, Issue #423).
    checked_at = models.DateTimeField(null=True, blank=True, help_text="Last live check.")
    checks = models.PositiveIntegerField(default=0, help_text="Live checks so far (spaces the next one).")
    engine = models.CharField(max_length=12, blank=True,
                              help_text="Fingerprint of the parsing code that gave the verdict.")

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"{self.url} [{self.status}]"


class ConfigProposal(models.Model):
    """A replacement scraper config generated for a site paused by a parse
    anomaly or gone stale (services/config_repair). Applied automatically only when it
    passes the objective gates; otherwise the user applies or dismisses it."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending review"
        APPLIED = "applied", "Applied"
        DISMISSED = "dismissed", "Dismissed"

    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="config_proposals")
    spec = models.JSONField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    listings = models.PositiveIntegerField(help_text="Listings the dry-run crawl found.")
    with_price = models.PositiveIntegerField()
    known = models.PositiveIntegerField(help_text="Active listings already stored for the site.")
    found_again = models.PositiveIntegerField(help_text="How many of those the new config finds.")
    complete = models.BooleanField(default=False)
    page_url = models.URLField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"proposal[{self.site_id}] {self.status}"


class Notification(models.Model):
    """Record of an alert already sent, for idempotency (alert each event once)."""

    class Kind(models.TextChoices):
        NEW_MATCH = "new_match", "New match"
        PRICE_DROP = "price_drop", "Price drop"
        REOPENED = "reopened", "Reserved -> active"
        DUPLICATE = "duplicate", "Duplicate to review"
        # Operational (health) alerts — distinct from match alerts.
        RUN_FAILURE = "run_failure", "Run/crawl failed"
        SITE_PAUSED = "site_paused", "Site paused (anomaly)"
        STALE = "stale", "Site stale (no recent success)"
        DEGRADED = "degraded", "Site degraded (below its usual listings or coverage)"
        DRIFT = "drift", "Site page structure changed"
        FX_UNAVAILABLE = "fx_unavailable", "FX rate unavailable"
        # Instant push (Issue #239), keyed per unit (Property), not per listing.
        PUSH_NEW = "push_new", "Pushed: new unit"
        PUSH_DROP = "push_drop", "Pushed: price cut"
        PUSH_HEARTBEAT = "push_heartbeat", "Pushed: daily heartbeat"

    listing = models.ForeignKey(
        Listing, on_delete=models.CASCADE, related_name="notifications", null=True, blank=True
    )
    kind = models.CharField(max_length=20, choices=Kind.choices)
    key = models.CharField(max_length=120)  # idempotency key per event
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["kind", "key"], name="unique_notification_event")
        ]

    def __str__(self):
        return f"{self.kind}:{self.key}"


class WatchRun(models.Model):
    """One invocation of ``run_watch`` (scheduled, manual button, or CLI).

    The durable record of what each crawl did, so the UI can show "last
    checked" and run history, and so the in-app "Run now" button can report
    results without parsing command output.
    """

    class Trigger(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"
        MANUAL = "manual", "Run now (in app)"
        CLI = "cli", "Command line"

    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        OK = "ok", "OK"
        PARTIAL = "partial", "Partial"  # some site failed / paused / incomplete
        FAILED = "failed", "Failed"     # the run itself crashed

    started_at = models.DateTimeField(default=timezone.now, db_index=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    trigger = models.CharField(max_length=10, choices=Trigger.choices, default=Trigger.CLI)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.RUNNING)
    site_filter = models.CharField(max_length=200, blank=True)
    sites_total = models.PositiveIntegerField(default=0)
    current_site = models.CharField(max_length=200, blank=True)
    current_site_started_at = models.DateTimeField(null=True, blank=True)
    fx_rate = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    fx_source = models.CharField(max_length=80, blank=True)
    new_duplicate_flags = models.PositiveIntegerField(default=0)
    match_alerts_sent = models.PositiveIntegerField(default=0)
    health_alerts_sent = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["-started_at", "-id"]

    def __str__(self):
        return f"run {self.pk} {self.trigger} {self.status} @ {self.started_at:%Y-%m-%d %H:%M}"

    @property
    def duration(self):
        if self.finished_at is None:
            return None
        return self.finished_at - self.started_at


class ManualRunRequest(models.Model):
    """Durable handoff from the local web UI to its detached crawl worker."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        DONE = "done", "Done"
        ERROR = "error", "Error"

    site_filter = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    active_key = models.CharField(max_length=8, null=True, blank=True, default="active", editable=False)
    requested_at = models.DateTimeField(default=timezone.now, db_index=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    worker_pid = models.PositiveIntegerField(null=True, blank=True)
    watch_run = models.OneToOneField(
        WatchRun, null=True, blank=True, on_delete=models.SET_NULL, related_name="manual_request"
    )
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["-requested_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["active_key"],
                condition=models.Q(active_key__isnull=False),
                name="one_active_manual_run_request",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(status__in=["pending", "running"], active_key="active")
                    | models.Q(status__in=["done", "error"], active_key__isnull=True)
                ),
                name="manual_run_request_active_key_matches_status",
            ),
        ]

class SiteRun(models.Model):
    """Per-site outcome within a WatchRun (mirrors ingest.RunReport)."""

    class Outcome(models.TextChoices):
        OK = "ok", "OK"
        INCOMPLETE = "incomplete", "Incomplete (no delisting)"
        TIMED_OUT = "timed_out", "Timed out (no delisting)"
        ANOMALY = "anomaly", "Parse anomaly (paused)"
        SKIPPED = "skipped", "Skipped (paused)"
        FAILED = "failed", "Failed"

    run = models.ForeignKey(WatchRun, on_delete=models.CASCADE, related_name="site_runs")
    # SET_NULL + a name copy so history survives deleting a site.
    site = models.ForeignKey(Site, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name="site_runs")
    site_name = models.CharField(max_length=200)
    outcome = models.CharField(max_length=12, choices=Outcome.choices)
    pages_fetched = models.PositiveIntegerField(default=0)
    duration_seconds = models.FloatField(default=0)
    requests_attempted = models.PositiveIntegerField(default=0)
    retry_count = models.PositiveIntegerField(default=0)
    quality_verdict = models.CharField(max_length=12, default="ok")
    quality_metrics = models.JSONField(default=dict, blank=True)
    last_progress = models.CharField(max_length=200, blank=True)
    seen = models.PositiveIntegerField(default=0)
    new_count = models.PositiveIntegerField(default=0)
    price_changes = models.PositiveIntegerField(default=0)
    reactivated = models.PositiveIntegerField(default=0)
    reopened = models.PositiveIntegerField(default=0)
    delisted = models.PositiveIntegerField(default=0)
    note = models.TextField(blank=True)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.site_name}: {self.outcome}"


class SyncState(models.Model):
    """Small key/value store for cloud-sync bookkeeping (watermarks)."""

    key = models.CharField(max_length=60, primary_key=True)
    value = models.CharField(max_length=200, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.key}={self.value}"


class ValuationRun(models.Model):
    """One offline training of the valuation model (Issue #233), with its temporal backtest.

    Estimates are only shown when ``passed`` (the backtest met ``valuation.model.GATE``). When only
    ``flags_shown`` (``FLAG_GATE``: a calibrated interval, a less accurate estimate), the viewer shows
    a "below expected" flag on listings priced under the interval's floor, and no price."""

    created_at = models.DateTimeField(default=timezone.now)
    rows = models.PositiveIntegerField(default=0, help_text="Units (Properties) trained on.")
    alpha = models.FloatField(default=0.2, help_text="1 - interval coverage target.")
    metrics = models.JSONField(default=dict, blank=True, help_text="Backtest: mape, coverage, folds...")
    passed = models.BooleanField(default=False)
    flags_shown = models.BooleanField(default=False, help_text="Only 'below expected' flags are shown.")
    note = models.CharField(max_length=300, blank=True)

    class Meta:
        get_latest_by = "created_at"

    def __str__(self):
        shown = "passed" if self.passed else "flags only" if self.flags_shown else "not shown"
        return f"valuation {self.created_at:%Y-%m-%d} ({shown})"


class ListingValuation(models.Model):
    """The latest estimate for one live sale listing (replaced on every valuation run)."""

    listing = models.OneToOneField(Listing, on_delete=models.CASCADE, related_name="valuation")
    run = models.ForeignKey(ValuationRun, on_delete=models.CASCADE, related_name="valuations")
    estimate_usd = models.DecimalField(max_digits=14, decimal_places=0)
    low_usd = models.DecimalField(max_digits=14, decimal_places=0)
    high_usd = models.DecimalField(max_digits=14, decimal_places=0)

    def __str__(self):
        return f"{self.listing_id}: USD {self.low_usd}-{self.high_usd}"


class Geocode(models.Model):
    """One address lookup (Issue #224), cached so an address is asked for once, ever.

    ``query`` is the normalized request ("02|monroe 5150"): agencies publishing the same address
    share it. ``status``: ok (a single, consistent match), not_found, ambiguous (several places),
    mismatch (the match is in another comuna than the published barrio), error (retry later)."""

    class Status(models.TextChoices):
        OK = "ok", "Located"
        NOT_FOUND = "not_found", "Not found"
        AMBIGUOUS = "ambiguous", "Ambiguous"
        MISMATCH = "mismatch", "Disagrees with the published barrio"
        ERROR = "error", "Error (retried)"

    query = models.CharField(max_length=300, unique=True)
    status = models.CharField(max_length=10, choices=Status.choices)
    lat = models.FloatField(null=True, blank=True)
    lon = models.FloatField(null=True, blank=True)
    matched = models.CharField(max_length=300, blank=True, help_text="The geocoder's normalized address.")
    area = models.CharField(max_length=120, blank=True, help_text="Comuna / partido of the match.")
    looked_up_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"{self.query}: {self.status}"


class FxDaily(models.Model):
    """One day's ARS/USD quote of one kind (Issue #244): the dated rate table every USD figure can be
    reproduced from. Filled by each run (DolarApi, today's quotes) and by ``fx_backfill``
    (ArgentinaDatos, history). A stored day is never overwritten by the backfill."""

    class Kind(models.TextChoices):
        OFICIAL = "oficial", "Official"
        MEP = "mep", "MEP (bolsa)"
        BLUE = "blue", "Blue"

    date = models.DateField()
    kind = models.CharField(max_length=8, choices=Kind.choices)
    buy = models.DecimalField(max_digits=12, decimal_places=4)
    sell = models.DecimalField(max_digits=12, decimal_places=4)
    source = models.CharField(max_length=80)
    fetched_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-date", "kind"]
        constraints = [models.UniqueConstraint(fields=["date", "kind"], name="fxdaily_one_per_day_kind")]

    @property
    def mid(self):
        """ARS per USD: the middle of the spread, as the run's conversion has always used."""
        return (self.buy + self.sell) / 2

    def __str__(self):
        return f"{self.date} {self.kind}: {self.mid}"


class UvaDaily(models.Model):
    """One day's UVA value in pesos (Issue #237), from the BCRA. The viewer's mortgage simulator counts the loan
    and the first instalment in UVA with the newest one. A stored day is never overwritten."""

    date = models.DateField(unique=True)
    value = models.DecimalField(max_digits=12, decimal_places=4)
    source = models.CharField(max_length=80, default="bcra")
    fetched_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-date"]

    def __str__(self):
        return f"{self.date} UVA {self.value}"


class MarketIndex(models.Model):
    """One week of the private market index for a barrio, or a barrio × kind (Issue #234).

    Built by ``manage.py market_index`` from stored listings (watcher/market/index.py); the
    medians are None under ``MIN_N`` units."""

    week_end = models.DateTimeField()
    barrio = models.CharField(max_length=60)
    kind = models.CharField(
        max_length=20, blank=True, help_text='"" = every home in the barrio; "rooms:N" = a room band.')
    active = models.PositiveIntegerField()
    usd_m2_median = models.FloatField(null=True, blank=True)
    usd_m2_p25 = models.FloatField(null=True, blank=True)
    usd_m2_p75 = models.FloatField(null=True, blank=True)
    new = models.PositiveIntegerField(default=0)
    removed = models.PositiveIntegerField(default=0)
    cut_share = models.FloatField(null=True, blank=True)
    dom_median_days = models.FloatField(null=True, blank=True)
    cut_median_pct = models.FloatField(null=True, blank=True, help_text="Median move of the cut units (negative %).")
    computed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-week_end", "barrio", "kind"]
        constraints = [models.UniqueConstraint(fields=["week_end", "barrio", "kind"], name="market_index_one_row")]

    def __str__(self):
        return f"{self.week_end:%Y-%m-%d} {self.barrio} {self.kind or 'all'}: {self.usd_m2_median}"


class CatalogStage(models.Model):
    """Local-only normalized pages. The contiguous prefix defines the resume cursor."""

    site = models.ForeignKey(Site, on_delete=models.CASCADE)
    position = models.PositiveIntegerField()
    signature = models.CharField(max_length=64)
    cursor = models.CharField(max_length=64)
    page = models.JSONField()
    started_at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["site", "position"], name="unique_stage_position")]


class CatalogCommit(models.Model):
    """Idempotency receipt for an already published site within a logical run."""

    site = models.ForeignKey(Site, on_delete=models.CASCADE)
    run = models.ForeignKey(WatchRun, on_delete=models.CASCADE)
    seen = models.PositiveIntegerField()
    complete = models.BooleanField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["site", "run"], name="unique_catalog_commit")]


class DetailRefresh(models.Model):
    """Local enrichment cache, independent of catalog presence and published attributes."""

    listing = models.OneToOneField(Listing, on_delete=models.CASCADE)
    version = models.CharField(max_length=64)
    last_success = models.DateTimeField(null=True)
    missing = models.JSONField(default=list)
    facts = models.JSONField(default=dict)
    failures = models.PositiveIntegerField(default=0)
    retry_at = models.DateTimeField()


class CatalogRecord(models.Model):
    """What one unit's own page said, for sites enumerated from their sitemap (Issue #72). Local only.

    ``row`` holds the normalized ParsedListing (never a description); it is null for a unit the spec leaves out
    (a rental) or whose page is gone, remembered so it isn't requested again every run."""

    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="catalog_records")
    publication_id = models.CharField(max_length=64)
    version = models.CharField(max_length=64)
    status = models.CharField(max_length=10)
    row = models.JSONField(null=True)
    checked_at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["site", "publication_id"], name="unique_catalog_record")]


class CatalogCache(models.Model):
    """Last validated local GET pages, replaced as one bounded set per source."""

    site = models.OneToOneField(Site, on_delete=models.CASCADE)
    reconciled_at = models.DateTimeField()
    entries = models.JSONField(default=dict)
