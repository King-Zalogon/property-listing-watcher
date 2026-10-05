"""The "All listings" view (Issue #137): every active/reserved listing, matching a search or not.

Matches only shows listings that satisfy some search. A listing with no neighborhood can never
satisfy a neighborhood filter (the Antar/Bercovich/Daniel Cohen sites publish none), so this view
is where those are reviewed: filter on neighborhood = "(none)".
"""
from dataclasses import dataclass
from decimal import Decimal

from ..normalize import compute_cost_per_m2
from .matching import _candidates, all_matches

NO_NEIGHBORHOOD = "__none__"  # the filter value for "listings with no neighborhood"
PAGE_SIZES = (25, 50, 100)   # rows per page the person can choose (Issue #182)
DEFAULT_PAGE_SIZE = 50

# key -> (label, value fn (None = missing, sorted last in both directions), default direction)
SORTS = {
    "newest": ("First seen", lambda r: r.listing.first_seen, "desc"),
    "price": ("Price", lambda r: r.usd_price, "asc"),
    "cost_m2": ("Cost/m²", lambda r: r.cost_per_m2, "asc"),
    "m2": ("m²", lambda r: r.m2, "desc"),
    "neighborhood": ("Neighborhood", lambda r: _text(r.listing.neighborhood), "asc"),
    "site": ("Site", lambda r: _text(r.listing.site.name), "asc"),
}


def _text(value):
    return (value or "").strip().casefold() or None


@dataclass
class Row:
    listing: object
    observation: object
    usd_price: Decimal | None
    cost_per_m2: Decimal | None
    m2: Decimal | None
    rooms: int | None
    is_match: bool

    @property
    def has_neighborhood(self):
        return bool((self.listing.neighborhood or "").strip())


def all_rows():
    match_ids = {m.listing.id for m in all_matches()}
    rows = []
    for listing in _candidates():
        obs = listing.recent_obs[0] if listing.recent_obs else None
        usd = obs.usd_price if obs else None
        m2 = obs.match_m2 if obs else None
        rows.append(Row(listing=listing, observation=obs, usd_price=usd,
                        cost_per_m2=compute_cost_per_m2(usd, m2) if obs else None,
                        m2=m2, rooms=obs.rooms if obs else None, is_match=listing.id in match_ids))
    return rows


def neighborhood_options(rows):
    """Distinct neighborhoods (as the listings spell them) with their counts, and how many have none."""
    counts = {}
    for r in rows:
        if r.has_neighborhood:
            name = r.listing.neighborhood.strip()
            counts[name] = counts.get(name, 0) + 1
    missing = sum(1 for r in rows if not r.has_neighborhood)
    return sorted(counts.items(), key=lambda kv: kv[0].casefold()), missing


def filter_rows(rows, neighborhood="", site=None, matching=""):
    """``neighborhood``: "" = any, NO_NEIGHBORHOOD = none, else a name. ``matching``: "" / "yes" / "no"."""
    out = []
    for r in rows:
        if neighborhood == NO_NEIGHBORHOOD:
            if r.has_neighborhood:
                continue
        elif neighborhood and (r.listing.neighborhood or "").strip().casefold() != neighborhood.casefold():
            continue
        if site is not None and r.listing.site_id != site:
            continue
        if matching == "yes" and not r.is_match:
            continue
        if matching == "no" and r.is_match:
            continue
        out.append(r)
    return out


def page_count(total, size):
    """Pages for ``total`` rows at ``size`` per page (at least 1)."""
    return max(1, -(-max(0, total) // size))


def page_window(current, total, around=2):
    """The page numbers to link under the table, with None for a gap: page_window(6, 120) ->
    [1, None, 4, 5, 6, 7, 8, None, 120]. Same rule as web/pager.js."""
    out, last = [], 0
    for n in range(1, total + 1):
        if n in (1, total) or abs(n - current) <= around:
            if n - last > 1:
                out.append(None)
            out.append(n)
            last = n
    return out


def sort_rows(rows, sort, direction):
    value = SORTS[sort][1]
    keyed = [(value(r), r) for r in rows]
    present = [kr for kr in keyed if kr[0] is not None]
    present.sort(key=lambda kr: kr[0], reverse=direction == "desc")
    return [r for _, r in present] + [r for v, r in keyed if v is None]
