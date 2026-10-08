"""How well the identity model agrees with the owner's own decisions (Issue #232).

Leave-one-out: each confirmed or rejected pair is scored by a model learned from every
*other* decision, so the report isn't flattered by the label it is checking.
"""
from django.core.management.base import BaseCommand

from watcher.identity import model as fs
from watcher.identity.compare import compare, record_for
from watcher.identity.resolve import human_decisions
from watcher.models import DuplicateFlag, Listing


def evaluate():
    decisions = human_decisions()
    ids = {i for pair in decisions for i in pair}
    records = {li.pk: record_for(li) for li in
               Listing.objects.filter(pk__in=ids).prefetch_related("observations")}
    labelled = [(compare(records[x], records[y]), status == DuplicateFlag.Status.CONFIRMED)
                for (x, y), status in decisions.items() if x in records and y in records]
    rows = {True: {"auto": 0, "review": 0, "separate": 0}, False: {"auto": 0, "review": 0, "separate": 0}}
    for i, (vector, same) in enumerate(labelled):
        others = labelled[:i] + labelled[i + 1:]
        params = fs.learn([v for v, s in others if s], [v for v, s in others if not s])
        p = fs.score(vector, params).probability
        outcome = ("auto" if p >= fs.AUTO_LINK and fs.auto_eligible(vector)
                   else "review" if p >= fs.REVIEW else "separate")
        rows[same][outcome] += 1
    return rows


class Command(BaseCommand):
    help = "Leave-one-out agreement of the identity model with the owner's duplicate decisions."

    def handle(self, *args, **options):
        rows = evaluate()
        same, diff = rows[True], rows[False]
        if not sum(same.values()) + sum(diff.values()):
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
