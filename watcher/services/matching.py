"""Filter listings against SearchCriteria.

USD is the comparison currency. ARS listings are compared on their converted
USD value (computed + stored at ingest), and flagged approximate. The v1 45k
floor is honored via ``price_min`` (kickstart §5).
"""
import re
from dataclasses import dataclass, field
from statistics import median

from django.db.models import Prefetch
from django.utils import timezone

from ..geo.barrios import same_barrio
from ..models import Listing, ListingStatus, Observation, SearchCriteria
from ..normalize import _fold_accents, compute_cost_per_m2, type_spelling
from .changes import detect_price_change


def days_ago_label(first_seen, now=None):
    """Human "X days ago" for a first_seen datetime (Prompt #20).

    Computed at render time — no stored age field. Clock skew (a first_seen in
    the future) reads as "today" rather than a negative count.
    """
    now = now or timezone.now()
    days = (now - first_seen).days
    if days <= 0:
        return "today"
    if days == 1:
        return "1 day ago"
    return f"{days} days ago"


@dataclass
class Match:
    listing: Listing
    observation: object
    usd_price: object
    converted: bool  # True -> show "price converted (approx.)"
    cost_per_m2: object = None     # derived at render time (Prompt #10b)
    is_new: bool = False           # first observation -> new since last run
    price_change: object = None    # PriceChange or None (UI-only delta)
    status: str = ""               # active / reserved (reserved is labeled)
    first_seen: object = None      # listing.first_seen (Prompt #20)
    days_ago: str = ""             # "today" / "1 day ago" / "N days ago"
    seen: bool = False             # user has reviewed this listing (Prompt #20)
    dismissed: bool = False        # "not interested" (hidden from the default view)
    note: str = ""
    searches: list = field(default_factory=list)  # names of the searches it matches
    search_ids: list = field(default_factory=list)
    area: object = None            # AreaStat for this listing's peer group, if big enough
    vs_area_pct: float | None = None  # cost/m² vs the area median (negative = cheaper)


def _fold(text):
    """Case- and accent-insensitive form: "Fondo de Comercio" == "fondo de comercio", "PH" == "ph"."""
    return _fold_accents(str(text or "")).casefold().strip()


def split_type_filter(entries):
    """["Departamento", "-Local"] -> (["departamento"], ["local"]). A leading "-" excludes; a bare "-" is ignored."""
    wanted, excluded = [], []
    for entry in entries or []:
        text = str(entry).strip()
        if text.startswith("-"):
            text = text[1:].strip()
            if text:
                excluded.append(_fold(text))
        elif text:
            wanted.append(_fold(text))
    return wanted, excluded


def property_type_allowed(entries, property_type, published=""):
    """Search property types (Issue #143). Plain entries are an allow-list matched on the whole type;
    "-word" entries exclude any type containing that word or phrase as whole words ("-local" drops
    "Local" and "Local comercial", not "Localidad"). Only exclusions = every type except those.

    ``published`` is the site's own wording (Issue #448): both are tried, so "-local comercial" and
    "Monoambiente" keep working although those listings are stored as Local and Departamento. A
    one-word entry also accepts other spellings of the same type ("Depto")."""
    wanted, excluded = split_type_filter(entries)
    names = {_fold(property_type), _fold(published)} - {""}
    if any(re.search(rf"(?<!\w){re.escape(word)}(?!\w)", name) for word in excluded for name in names):
        return False
    return not wanted or any(word in names or _fold(type_spelling(word)) in names for word in wanted)


def exclusion_reason(criteria, listing, obs):
    """Return the first rule a listing fails, or None if it matches.

    Used both for matching (None == match) and for the validate_matches tally.
    """
    if criteria.operation_type and listing.operation_type != criteria.operation_type:
        return "operation"

    if criteria.neighborhoods and not any(same_barrio(listing.neighborhood, n) for n in criteria.neighborhoods):
        return "neighborhood"

    if criteria.property_types and not property_type_allowed(
            criteria.property_types, listing.property_type, listing.property_type_published):
        return "property_type"

    # Price (compared in USD). Missing/zero price -> not a match for v1.
    if criteria.price_min is not None or criteria.price_max is not None:
        usd = obs.usd_price
        if usd is None:
            return "price_missing"
        if criteria.price_min is not None and usd < criteria.price_min:
            return "price_floor"
        if criteria.price_max is not None and usd > criteria.price_max:
            return "price_cap"

    # Covered m2 (falls back to total built when covered is absent).
    if criteria.m2_min is not None or criteria.m2_max is not None:
        m2 = obs.match_m2
        if m2 is None:
            return "m2_missing"
        if criteria.m2_min is not None and m2 < criteria.m2_min:
            return "m2_min"
        if criteria.m2_max is not None and m2 > criteria.m2_max:
            return "m2_max"

    if criteria.rooms_min is not None or criteria.rooms_max is not None:
        if obs.rooms is None:
            return "rooms_missing"
        if criteria.rooms_min is not None and obs.rooms < criteria.rooms_min:
            return "rooms_min"
        if criteria.rooms_max is not None and obs.rooms > criteria.rooms_max:
            return "rooms_max"

    return None


def _passes(criteria, listing, obs):
    return exclusion_reason(criteria, listing, obs) is None


def _candidates():
    """Active + reserved listings with only their two newest observations.

    Reserved listings are included (labeled) — a reservation can fall through,
    so a reserved-but-matching property is still an opportunity for the user.
    The sliced prefetch keeps this one query no matter how much history each
    listing has accumulated (every run appends an Observation).
    """
    recent = Observation.objects.order_by("-scraped_at", "-id")[:2]
    return list(
        Listing.objects.filter(status__in=[ListingStatus.ACTIVE, ListingStatus.RESERVED])
        .select_related("site")
        .prefetch_related(Prefetch("observations", queryset=recent, to_attr="recent_obs"))
    )


def _build_match(listing):
    obs = listing.recent_obs[0]
    return Match(
        listing=listing,
        observation=obs,
        usd_price=obs.usd_price,
        converted=bool(obs.converted),
        # Derived at render time from the current observation, not
        # the stored field -- always reflects usd_price/match_m2
        # as shown, regardless of whether cost_per_m2 was backfilled.
        cost_per_m2=compute_cost_per_m2(obs.usd_price, obs.match_m2),
        is_new=len(listing.recent_obs) == 1,  # only one observation ever
        price_change=detect_price_change(listing, listing.recent_obs),
        status=listing.status,
        first_seen=listing.first_seen,
        days_ago=days_ago_label(listing.first_seen),
        seen=listing.seen,
        dismissed=listing.dismissed_at is not None,
        note=listing.note,
    )


def matches_for(criteria, candidates=None):
    """Return Match objects for active listings satisfying the criteria."""
    candidates = _candidates() if candidates is None else candidates
    results = [_build_match(listing) for listing in candidates
               if listing.recent_obs and _passes(criteria, listing, listing.recent_obs[0])]
    _sort_by_cost_per_m2(results)
    return results


def _sort_by_cost_per_m2(matches):
    # Lowest cost/m² first (best value first); null cost/m² sorts last, not
    # first -- stable sort so ties keep their prior relative order.
    matches.sort(key=lambda m: (m.cost_per_m2 is None, m.cost_per_m2 or 0))


def _text(value):
    """Case- and accent-insensitive sort value for text columns ('' sorts as missing)."""
    value = _fold_accents((value or "").strip()).lower()
    return value or None


# key -> (label, ascending value fn, default direction). Value fns return the natural
# ascending value, or None when missing; ``sort_matches`` puts None last in BOTH
# directions. Defaults keep the pre-#45 behaviour (cost/m² low first, newest first, ...).
SORTS = {
    "cost_m2": ("Cost/m²", lambda m: m.cost_per_m2, "asc"),
    "price": ("Price", lambda m: m.usd_price, "asc"),
    "newest": ("First seen", lambda m: m.first_seen.timestamp(), "desc"),
    "vs_area": ("Cheapest vs area", lambda m: m.vs_area_pct, "asc"),
    "m2": ("m²", lambda m: m.observation.match_m2, "desc"),
    "rooms": ("Rooms", lambda m: m.observation.rooms, "asc"),
    "neighborhood": ("Neighborhood", lambda m: _text(m.listing.neighborhood), "asc"),
    "address": ("Address", lambda m: _text(m.listing.address_block), "asc"),
    "site": ("Site", lambda m: _text(m.listing.site.name), "asc"),
}


def sort_matches(matches, sort="cost_m2", direction=None):
    """Sort ``matches`` by a SORTS key (unknown -> cost/m²) in ``direction``
    ('asc'/'desc'; anything else -> the key's default). Missing values go last
    whichever the direction; ties keep their prior order."""
    key = sort if sort in SORTS else "cost_m2"
    _, value, default = SORTS[key]
    descending = (direction if direction in ("asc", "desc") else default) == "desc"
    keyed = [(value(m), m) for m in matches]
    present = sorted((p for p in keyed if p[0] is not None), key=lambda p: p[0], reverse=descending)
    return [m for _, m in present] + [m for v, m in keyed if v is None]


def effective_direction(sort, direction=None):
    """The direction ``sort_matches`` will use (for headers/aria-sort)."""
    default = SORTS.get(sort, SORTS["cost_m2"])[2]
    return direction if direction in ("asc", "desc") else default


def changes_since(matches, since):
    """Listing ids that are new, or dropped in price, after ``since``.

    Dismissed listings are ignored (they're out of the user's way on purpose).
    Returns (new_ids, price_drop_ids)."""
    new, drops = set(), set()
    if since is None:
        return new, drops
    for m in matches:
        if m.dismissed:
            continue
        if m.first_seen > since:
            new.add(m.listing.id)
        elif (m.price_change and m.price_change.direction == "down"
              and m.observation.scraped_at > since):
            drops.add(m.listing.id)
    return new, drops


def triage(matches, *, show="open", sort="cost_m2", direction=None, hide_seen=False, search=None):
    """Filter/sort for the Matches page. ``show``: open (not dismissed),
    dismissed, or all; ``search``: only matches of that SearchCriteria id.
    Returns (visible, dismissed_count)."""
    if search is not None:
        matches = [m for m in matches if search in m.search_ids]
    dismissed_count = sum(1 for m in matches if m.dismissed)
    if show == "open":
        matches = [m for m in matches if not m.dismissed]
    elif show == "dismissed":
        matches = [m for m in matches if m.dismissed]
    if hide_seen:
        matches = [m for m in matches if not m.seen]
    return sort_matches(matches, sort, direction), dismissed_count


def hidden_seen_count(matches, show="open", search=None):
    """How many seen rows "Hide seen" removes from the current view (Issue #46), so the
    toggle's count equals what a click hides. Same scope rules as ``triage``."""
    if search is not None:
        matches = [m for m in matches if search in m.search_ids]
    if show == "open":
        matches = [m for m in matches if not m.dismissed]
    elif show == "dismissed":
        matches = [m for m in matches if m.dismissed]
    return sum(1 for m in matches if m.seen)


AREA_MIN_SAMPLE = 5


@dataclass
class AreaStat:
    neighborhood: str
    surface_kind: str
    median: object   # Decimal USD/m²
    count: int


def area_medians(candidates):
    """Median USD/m² per (neighborhood, operation, surface kind) over every
    active/reserved listing -- not just matches -- so "cheap for the area" is
    judged against the whole market the watcher sees. Groups smaller than
    AREA_MIN_SAMPLE are left out (a median of 2 says nothing)."""
    groups = {}
    for listing in candidates:
        if not listing.recent_obs or not listing.neighborhood:
            continue
        obs = listing.recent_obs[0]
        cost = compute_cost_per_m2(obs.usd_price, obs.match_m2)
        if cost is None:
            continue
        key = (listing.neighborhood, listing.operation_type, obs.surface_kind)
        groups.setdefault(key, []).append(cost)
    return {key: AreaStat(key[0], key[2], median(costs), len(costs))
            for key, costs in groups.items() if len(costs) >= AREA_MIN_SAMPLE}


def area_comparison(listing, obs):
    """(AreaStat, pct) for one listing's current observation, or (None, None)."""
    cost = compute_cost_per_m2(obs.usd_price, obs.match_m2) if obs else None
    if cost is None:
        return None, None
    stat = area_medians(_candidates()).get((listing.neighborhood, listing.operation_type, obs.surface_kind))
    if stat is None or not stat.median:
        return None, None
    return stat, float((cost - stat.median) / stat.median * 100)


def _attach_area(match, medians):
    key = (match.listing.neighborhood, match.listing.operation_type, match.observation.surface_kind)
    stat = medians.get(key)
    if stat is None or match.cost_per_m2 is None or not stat.median:
        return
    match.area = stat
    match.vs_area_pct = float((match.cost_per_m2 - stat.median) / stat.median * 100)


def merge_matches(searches, candidates, search_id=lambda c: c.id):
    """Matches of ``candidates`` across ``searches`` (any iterable of criteria, saved or not),
    de-duplicated by listing; each Match lists every search it satisfies (``searches``, with ids from
    ``search_id`` in ``search_ids``). One person's filters at a time (Issue #160)."""
    by_listing = {}
    out = []
    for criteria in searches:
        for m in matches_for(criteria, candidates):
            existing = by_listing.get(m.listing.id)
            if existing is None:
                by_listing[m.listing.id] = existing = m
                out.append(m)
            existing.searches.append(criteria.name)
            existing.search_ids.append(search_id(criteria))
    medians = area_medians(candidates)
    for m in out:
        _attach_area(m, medians)
    # Re-sort after merging: matches_for's per-criteria order doesn't hold
    # once multiple enabled criteria are interleaved.
    _sort_by_cost_per_m2(out)
    return out


def all_matches():
    """Matches across every enabled criteria, de-duplicated by listing; each
    Match lists every search it satisfies (``searches``, with ids in
    ``search_ids``)."""
    candidates = _candidates()  # loaded once, tested against every search
    return merge_matches(SearchCriteria.objects.filter(enabled=True).order_by("id"), candidates)
