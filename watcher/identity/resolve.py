"""Group live listings into Properties and keep the duplicate review queue (Issue #232).

One pass:

1. Reduce every live listing to a ``Record`` and pair them within blocks (same
   property type and address block, different sites; see ``compare.candidate``).
2. Learn the Fellegi-Sunter parameters from the owner's past decisions and score
   every pair.
3. Cluster: the owner's confirmed pairs are must-links, their rejected pairs are
   cannot-links, and pairs at or above the auto-link threshold join greedily from the
   most to the least likely, never across a cannot-link.
4. Persist: one ``DuplicateFlag`` per scored pair worth keeping (``auto`` for a direct
   auto link, ``pending`` for the review band), stale machine flags rejected, and a
   stable ``Property`` id on every live listing.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import combinations

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from ..models import DuplicateFlag, Listing, ListingStatus, Property
from . import model as fs
from .compare import (
    RELIST_WINDOW,
    candidate,
    compare,
    different_doors,
    is_relist,
    overlapping,
    record_for,
    unit_level,
)

LIVE = (ListingStatus.ACTIVE, ListingStatus.RESERVED)
Status = DuplicateFlag.Status
HUMAN = DuplicateFlag.DecidedBy.HUMAN
MODEL = DuplicateFlag.DecidedBy.MODEL


def ordered(x, y):
    return (x, y) if x < y else (y, x)


@dataclass
class ScoredPair:
    a: int
    b: int
    vector: dict
    score: fs.Score
    relist: bool = False    # one ended before the other began: the same unit listed again
    commodity: bool = False  # garages, storage units: many identical ones in one building

    @property
    def auto(self):
        return (not self.commodity and self.score.probability >= fs.AUTO_LINK
                and fs.auto_eligible(self.vector))


@dataclass
class Result:
    pairs: list = field(default_factory=list)          # every ScoredPair
    linked: list = field(default_factory=list)         # pairs joined automatically this run
    new_pending: list = field(default_factory=list)    # (listing_a, listing_b) newly queued for review
    rejected: list = field(default_factory=list)       # machine flags dropped as stale or unlikely
    review: list = field(default_factory=list)         # ScoredPairs in the review band (pending), dry run too
    clusters: dict = field(default_factory=dict)       # listing id -> cluster root id
    params: fs.Params | None = None


# Units a building has many identical copies of (same m2, same price): a match on every
# feature is still not proof, so they always go to the owner (owner data, 2026-10-08).
COMMODITY_TYPES = ("cochera", "garage", "garaje", "baulera", "box")


def is_commodity(record):
    return any(word in record.property_type for word in COMMODITY_TYPES)


def candidate_pairs(records):
    blocks = defaultdict(list)
    for r in records:
        blocks[(r.property_type, r.block_key)].append(r)
    return [(a, b) for group in blocks.values()
            for a, b in combinations(sorted(group, key=lambda r: r.listing_id), 2)
            if candidate(a, b)]


def human_decisions():
    flags = DuplicateFlag.objects.filter(decided_by=HUMAN, status__in=(Status.CONFIRMED, Status.REJECTED))
    return {ordered(f.listing_a_id, f.listing_b_id): f.status for f in flags}


def labelled_vectors(decisions):
    """{pair: (vector, confirmed?)} for every owner decision whose listings still exist."""
    ids = {i for pair in decisions for i in pair}
    records = {li.pk: record_for(li) for li in
               Listing.objects.filter(pk__in=ids).prefetch_related("observations")}
    return {(x, y): (compare(records[x], records[y]), status == Status.CONFIRMED)
            for (x, y), status in decisions.items() if x in records and y in records}


def learned_params(decisions, population):
    """m from the owner's confirmed pairs (live or not: a decision stays evidence); u from the
    candidate-pair population, minus the confirmed pairs (see ``model.learn``).

    ``population`` is {pair: vector}."""
    labelled = labelled_vectors(decisions)
    confirmed = {pair for pair, (_, same) in labelled.items() if same}
    return fs.learn([vec for vec, same in labelled.values() if same],
                    [vec for pair, vec in population.items() if pair not in confirmed])


def conflict(a, b):
    """Records that can never be one unit, so no chain of links may join them: the same site
    at the same time (a site doesn't publish a unit twice at once), two different exact
    doors (Issue #44), or two different floors/units."""
    if a.site_id == b.site_id and overlapping(a, b):
        return True
    return different_doors(a, b) or unit_level(a, b) == "diff"


class Clusters:
    """Union-find with cannot-link constraints checked on every join (so a chain
    A-B-C never joins A and C when they can't be the same unit)."""

    def __init__(self, ids, cannot):
        self.parent = {i: i for i in ids}
        self.members = {i: {i} for i in ids}
        self.cannot = cannot   # callable (x, y) -> bool

    def find(self, x):
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def join(self, x, y):
        """Merge the two clusters unless that would put a cannot-link pair together."""
        rx, ry = self.find(x), self.find(y)
        if rx == ry:
            return False
        if any(self.cannot(p, q) for p in self.members[rx] for q in self.members[ry]):
            return False
        if len(self.members[rx]) < len(self.members[ry]):
            rx, ry = ry, rx
        self.parent[ry] = rx
        self.members[rx] |= self.members.pop(ry)
        return True


def resolve(*, dry_run=False):
    # Live listings, plus the recently delisted ones a relist could continue.
    recent = timezone.now() - RELIST_WINDOW
    listings = list(Listing.objects.filter(Q(status__in=LIVE) | Q(last_seen__gte=recent))
                    .select_related("site").prefetch_related("observations"))
    by_id = {li.pk: li for li in listings}
    records = [record_for(li) for li in listings]
    decisions = human_decisions()
    candidates = candidate_pairs(records)
    population = {ordered(a.listing_id, b.listing_id): compare(a, b) for a, b in candidates}
    params = learned_params(decisions, population)
    result = Result(params=params)
    result.pairs = [ScoredPair(a.listing_id, b.listing_id, vec, fs.score(vec, params), is_relist(a, b),
                               is_commodity(a))
                    for a, b in candidates
                    for vec in (population[ordered(a.listing_id, b.listing_id)],)]

    rejected = {pair for pair, status in decisions.items() if status == Status.REJECTED}
    by_record = {r.listing_id: r for r in records}
    clusters = Clusters(by_id, lambda x, y: ordered(x, y) in rejected
                        or conflict(by_record[x], by_record[y]))
    for (x, y), status in sorted(decisions.items()):
        if status == Status.CONFIRMED and x in by_id and y in by_id:
            clusters.join(x, y)
    for pair in sorted(result.pairs, key=lambda p: (-p.score.probability, p.a, p.b)):
        if pair.auto and ordered(pair.a, pair.b) not in decisions and clusters.join(pair.a, pair.b):
            result.linked.append(pair)
    result.clusters = {i: clusters.find(i) for i in by_id}
    linked = {ordered(p.a, p.b) for p in result.linked}
    result.review = [p for p in result.pairs
                     if p.score.probability >= fs.REVIEW and ordered(p.a, p.b) not in decisions
                     and ordered(p.a, p.b) not in linked and result.clusters[p.a] != result.clusters[p.b]]

    if not dry_run:
        with transaction.atomic():
            _save_flags(result, by_id, decisions)
            _assign_properties(result.clusters, by_id)
    return result


def _save_flags(result, by_id, decisions):
    now = timezone.now()
    linked = {ordered(p.a, p.b) for p in result.linked}
    flags = {ordered(f.listing_a_id, f.listing_b_id): f for f in
             DuplicateFlag.objects.filter(listing_a__in=by_id, listing_b__in=by_id)}
    scored = set()
    for pair in result.pairs:
        key = ordered(pair.a, pair.b)
        scored.add(key)
        flag = flags.get(key)
        fields = {"score": pair.score.probability,
                  "explanation": {**pair.score.explanation, "relist": pair.relist}}
        if key in decisions:                         # the owner's call stands; refresh the score
            _update(flag, fields)
            continue
        if key in linked:
            status = Status.AUTO
        elif result.clusters[pair.a] == result.clusters[pair.b]:
            status = None                            # same Property through other links
        elif pair.score.probability >= fs.REVIEW:
            status = Status.PENDING
        else:
            status = Status.REJECTED
        if flag is None:
            if status in (Status.AUTO, Status.PENDING):
                lo, hi = by_id[key[0]], by_id[key[1]]
                DuplicateFlag.objects.create(listing_a=lo, listing_b=hi, status=status,
                                             match_reason=_reason(lo, hi, pair), **fields)
                if status == Status.PENDING:
                    result.new_pending.append((lo, hi))
        elif status is None:
            flag.delete()
        elif status == Status.REJECTED:
            _reject(flag, now, fields, result)
        else:
            _update(flag, {**fields, "status": status})
    # Machine flags the blocking no longer produces (a fixed normalizer, an edited
    # address): not the same unit any more, as the old stale-flag cleanup did.
    for key, flag in flags.items():
        if (key not in scored and flag.decided_by != HUMAN and flag.status in (Status.PENDING, Status.AUTO)
                and (by_id[key[0]].status in LIVE or by_id[key[1]].status in LIVE)):
            _reject(flag, now, {}, result)


def _update(flag, fields):
    if flag is None:
        return
    for name, value in fields.items():
        setattr(flag, name, value)
    flag.save(update_fields=list(fields))


def _reject(flag, now, fields, result):
    if flag.status == Status.REJECTED:
        _update(flag, fields)
        return
    _update(flag, {**fields, "status": Status.REJECTED, "decided_by": MODEL, "user_decision_at": now})
    result.rejected.append(flag)


def _assign_properties(clusters, by_id):
    """Give every cluster with a live listing a Property, keeping the id most of its listings
    (delisted ones included, so a relist continues its Property) already had. Delisted listings
    are history: they keep the Property they had."""
    groups = defaultdict(list)
    for listing_id, root in clusters.items():
        groups[root].append(by_id[listing_id])
    taken, changed, need_new = set(), [], []
    for group in sorted(groups.values(), key=lambda g: (-len(g), min(li.pk for li in g))):
        live = [li for li in group if li.status in LIVE]
        if not live:
            continue
        # Delisted listings that never had a Property (older than identity resolution) join it.
        live += [li for li in group if li.status not in LIVE and li.property_id is None]
        counts = Counter(li.property_id for li in group if li.property_id)
        keep = next((pid for pid, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
                     if pid not in taken), None)
        if keep is None:
            need_new.append(live)
            continue
        taken.add(keep)
        changed += _point(live, keep)
    for group, prop in zip(need_new, Property.objects.bulk_create([Property() for _ in need_new]),
                           strict=True):
        changed += _point(group, prop.pk)
    Listing.objects.bulk_update(changed, ["property"], batch_size=500)
    Property.objects.filter(listings__isnull=True).delete()


def _point(group, property_id):
    moved = [li for li in group if li.property_id != property_id]
    for li in moved:
        li.property_id = property_id
    return moved


def _reason(a, b, pair):
    top = sorted((f for f in pair.score.explanation["features"] if f["level"]),
                 key=lambda f: -abs(f["weight"]))[:3]
    evidence = ", ".join(f"{f['feature']} {f['level']} ({f['weight']:+.1f})" for f in top)
    return (f"{pair.score.probability:.0%} same unit: {evidence}. "
            f"{a.site.name} vs {b.site.name}; agencies '{a.source_agency}' vs '{b.source_agency}'.")
