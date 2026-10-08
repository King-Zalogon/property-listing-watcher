"""Infer a missing barrio from the other listings on the same street block (Issue #224).

Some sites publish no barrio at all (Antar, Bercovich, Daniel Cohen), so their listings could
never match a barrio filter. But the street address is there, and other listings on the same
street block usually do say which barrio they are in. The gazetteer is those votes:

* a vote is a listing whose published neighborhood names a CABA barrio, keyed by its street and
  100-number block (``address_block_key``: "giribone 2300");
* a block is **decided** when it has at least ``MIN_VOTES`` votes and one barrio holds at least
  ``MIN_SHARE`` of them. A block on a barrio boundary splits its votes and stays undecided;
* a listing with no barrio takes its own block's barrio when that block is decided; else, when
  the nearest decided blocks on both sides of it on the same street (at most ``MAX_GAP``
  numbers away) agree, it takes that barrio. One-sided extrapolation is never used: past the
  last known block the street may well cross into another barrio.

Listings whose published neighborhood names a place outside CABA (a GBA locality) vote too, for
that place: a street name repeated in Vicente López then splits the block instead of pulling a
GBA listing into a CABA barrio. Only a CABA barrio is ever inferred.

Every inferred barrio is marked (``Listing.neighborhood_source == "inferred"``) and shown as
such; a published one always wins. ``evaluate`` measures accuracy and coverage leave-one-out
on the listings that do publish a barrio (``manage.py infer_barrios --eval``).
"""
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass

from ..normalize import address_block_key, key_has_house_block
from .barrios import canonical_barrio, fold

MIN_VOTES = 2
MIN_SHARE = 0.8
MAX_GAP = 300          # house numbers between the listing and each neighbouring decided block


def street_block(address_block, key=""):
    """(street, block number) of an address, or None when it has no house-number block."""
    key = key or address_block_key(address_block)
    if not key or not key_has_house_block(key):
        return None
    street, _, number = key.rpartition(" ")
    return (street, int(number)) if street else None


def vote_of(published):
    """What a published neighborhood votes for: the official barrio, the folded name of a place
    outside CABA, or None (nothing published)."""
    if not (published or "").strip():
        return None
    return canonical_barrio(published) or "~" + fold(published)


@dataclass(frozen=True)
class Inference:
    barrio: str
    how: str          # "block" (its own block decided) or "between" (both neighbours agree)


class Gazetteer:
    def __init__(self, votes, *, min_votes=MIN_VOTES, min_share=MIN_SHARE, max_gap=MAX_GAP):
        """``votes``: iterable of ((street, block), vote)."""
        self.counts = defaultdict(Counter)
        for key, vote in votes:
            self.counts[key][vote] += 1
        self.min_votes, self.min_share, self.max_gap = min_votes, min_share, max_gap
        self._streets = None

    def decided(self, key, counts=None):
        """The barrio a block is decided for, or None."""
        counts = counts if counts is not None else self.counts.get(key)
        if not counts:
            return None
        total = sum(counts.values())
        winner, n = counts.most_common(1)[0]
        if total < self.min_votes or n / total < self.min_share or winner.startswith("~"):
            return None
        return winner

    def _decided_blocks(self):
        if self._streets is None:
            streets = defaultdict(list)
            for (street, block), counts in self.counts.items():
                streets[street].append((block, self.decided(None, counts), sum(counts.values())))
            self._streets = {s: sorted(v) for s, v in streets.items()}
        return self._streets

    def infer(self, key, exclude=None):
        """The barrio for a (street, block), or None. ``exclude``: one vote to leave out (the
        listing being evaluated)."""
        if key is None:
            return None
        own = self.counts.get(key, Counter())
        if exclude is not None and own:
            own = own.copy()
            own[exclude] -= 1
            own = +own
        if own and sum(own.values()) >= self.min_votes:
            # Enough votes on its own block: they decide, a split block stays unknown.
            barrio = self.decided(key, own)
            return Inference(barrio, "block") if barrio else None
        if own and any(v.startswith("~") for v in own):
            return None
        street, block = key
        blocks = self._decided_blocks().get(street, [])
        i = bisect_left(blocks, (block,))
        below = next((b for b in reversed(blocks[:i]) if b[0] < block), None)
        above = next((b for b in blocks[i:] if b[0] > block), None)
        if not (below and above) or block - below[0] > self.max_gap or above[0] - block > self.max_gap:
            return None
        if below[1] and below[1] == above[1] and (not own or set(own) == {below[1]}):
            return Inference(below[1], "between")
        return None


def build(listings):
    """A Gazetteer from listings carrying ``address_block``/``address_block_key`` and
    ``neighborhood_published``."""
    return Gazetteer(
        (key, vote) for li in listings
        for key in (street_block(li.address_block, li.address_block_key),)
        for vote in (vote_of(li.neighborhood_published),)
        if key and vote)


def infer_all(*, dry_run=False):
    """Set (or clear) the inferred barrio of every listing that publishes none. Returns
    {"inferred": n, "cleared": n, "unchanged": n}."""
    from ..models import Listing

    listings = list(Listing.objects.only(
        "id", "address_block", "address_block_key", "neighborhood", "neighborhood_published",
        "neighborhood_source"))
    gaz = build(listings)
    changed, stats = [], Counter()
    for li in listings:
        if li.neighborhood_source == "published":
            continue
        found = gaz.infer(street_block(li.address_block, li.address_block_key))
        new = (found.barrio, "inferred") if found else ("", "")
        if (li.neighborhood, li.neighborhood_source) == new:
            stats["unchanged"] += 1
            continue
        stats["inferred" if found else "cleared"] += 1
        li.neighborhood, li.neighborhood_source = new
        changed.append(li)
    if not dry_run:
        Listing.objects.bulk_update(changed, ["neighborhood", "neighborhood_source"], batch_size=500)
    return {k: stats[k] for k in ("inferred", "cleared", "unchanged")}


def evaluate(listings):
    """Leave-one-out on listings that publish a CABA barrio: hide each one's own vote, infer,
    compare. Returns (correct, wrong, unknown, errors[(listing, inferred)])."""
    gaz = build(listings)
    correct = wrong = unknown = 0
    errors = []
    for li in listings:
        truth = canonical_barrio(li.neighborhood_published)
        key = street_block(li.address_block, li.address_block_key)
        if not truth or key is None:
            continue
        found = gaz.infer(key, exclude=truth)
        if found is None:
            unknown += 1
        elif found.barrio == truth:
            correct += 1
        else:
            wrong += 1
            errors.append((li, found))
    return correct, wrong, unknown, errors
