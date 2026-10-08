"""How well the identity model agrees with the owner's own decisions (Issue #232).

Leave-one-out: each confirmed or rejected pair is scored by a model whose ``m`` is learned
from every *other* confirmed pair, and whose ``u`` comes from the candidate-pair population
without that pair, so the report isn't flattered by the label it is checking. ``--pairs``
prints every labelled pair with its comparison levels, to see *why* a pair lands where it does.
"""
from django.core.management.base import BaseCommand

from watcher.identity import model as fs
from watcher.identity.compare import candidate, compare, record_for
from watcher.identity.resolve import LIVE, RELIST_WINDOW, candidate_pairs, human_decisions, ordered
from watcher.models import Listing


def evaluate():
    """(rows, details): outcome counts per truth, and one dict per labelled pair."""
    from django.db.models import Q
    from django.utils import timezone

    decisions = human_decisions()
    ids = {i for pair in decisions for i in pair}
    live = (Listing.objects.filter(Q(status__in=LIVE) | Q(last_seen__gte=timezone.now() - RELIST_WINDOW))
            .select_related("site").prefetch_related("observations"))
    labelled_listings = Listing.objects.filter(pk__in=ids).select_related("site").prefetch_related("observations")
    listings = {li.pk: li for li in [*live, *labelled_listings]}
    records = {pk: record_for(li) for pk, li in listings.items()}
    population = {ordered(a.listing_id, b.listing_id): compare(a, b)
                  for a, b in candidate_pairs([records[pk] for pk in {li.pk for li in live}])}
    labelled = {pair: (compare(records[pair[0]], records[pair[1]]), status == "confirmed")
                for pair, status in decisions.items() if pair[0] in records and pair[1] in records}
    confirmed = {pair for pair, (_, same) in labelled.items() if same}

    rows = {True: {"auto": 0, "review": 0, "separate": 0}, False: {"auto": 0, "review": 0, "separate": 0}}
    details = []
    for pair, (vector, same) in sorted(labelled.items()):
        matches = [vec for other, (vec, s) in labelled.items() if s and other != pair]
        pop = [vec for other, vec in population.items() if other != pair and other not in confirmed]
        p = fs.score(vector, fs.learn(matches, pop)).probability
        compared = candidate(records[pair[0]], records[pair[1]])
        # A pair the blocking or the hard rules never compare is kept separate by the real
        # resolution, whatever its score (unless the owner confirmed it: a must-link).
        outcome = ("separate" if not compared
                   else "auto" if p >= fs.AUTO_LINK and fs.auto_eligible(vector)
                   else "review" if p >= fs.REVIEW else "separate")
        rows[same][outcome] += 1
        a, b = (listings[i] for i in pair)
        details.append({"pair": pair, "same": same, "p": p, "outcome": outcome, "vector": vector,
                        "candidate": compared,
                        "a": f"{a.site.name}: {a.property_type} · {a.address_block}",
                        "b": f"{b.site.name}: {b.property_type} · {b.address_block}"})
    return rows, details


NOT_COMPARED = " [never compared: different type/block, doors or one site at once]"


class Command(BaseCommand):
    help = "Leave-one-out agreement of the identity model with the owner's duplicate decisions."

    def add_arguments(self, parser):
        parser.add_argument("--pairs", action="store_true",
                            help="Print every labelled pair: truth, outcome, probability and levels.")

    def handle(self, *args, **options):
        rows, details = evaluate()
        same, diff = rows[True], rows[False]
        if not details:
            self.stdout.write("No confirmed or rejected duplicate decisions yet.")
            return
        for label, r in (("confirmed (same unit)", same), ("rejected (different)", diff)):
            self.stdout.write(f"{label:24} auto {r['auto']:4}  review {r['review']:4}  separate {r['separate']:4}")
        links = same["auto"] + diff["auto"]
        precision = same["auto"] / links if links else None
        recall = (same["auto"] + same["review"]) / sum(same.values()) if sum(same.values()) else None
        self.stdout.write(
            f"auto-link precision: {'n/a' if precision is None else f'{precision:.1%}'} · "
            f"duplicates found (auto or review): {'n/a' if recall is None else f'{recall:.1%}'}")
        if diff["auto"]:
            self.stdout.write(self.style.WARNING(
                f"{diff['auto']} pair(s) you rejected would be linked automatically: review the thresholds."))
        if options["pairs"]:
            for d in details:
                levels = " ".join(f"{k}={v or '-'}" for k, v in d["vector"].items())
                self.stdout.write(
                    f"\n{d['pair'][0]}~{d['pair'][1]} {'SAME' if d['same'] else 'DIFF'} -> {d['outcome']} "
                    f"({d['p']:.1%}){'' if d['candidate'] else NOT_COMPARED}\n"
                    f"  {d['a']}\n  {d['b']}\n  {levels}")
