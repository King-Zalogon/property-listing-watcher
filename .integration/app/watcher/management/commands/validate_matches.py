"""Read-only filter validation with ad-hoc overrides.

Runs the real matching rules with CLI overrides WITHOUT touching the stored
SearchCriteria, so you can eyeball which listings include/exclude on live data
and follow source links to confirm. Nothing is written to the DB.

    python manage.py validate_matches --neighborhood "Villa Urquiza" --no-max-price
"""
from collections import Counter

from django.core.management.base import BaseCommand

from watcher.models import Currency, Listing, ListingStatus, Operation, SearchCriteria
from watcher.normalize import compute_cost_per_m2
from watcher.services.matching import days_ago_label, exclusion_reason


class Command(BaseCommand):
    help = "Validate filtering with ad-hoc overrides (read-only; stored criteria untouched)."

    def add_arguments(self, parser):
        parser.add_argument("--neighborhood", action="append", help="Repeatable; overrides neighborhoods.")
        parser.add_argument("--operation", choices=[Operation.SALE, Operation.RENT])
        parser.add_argument("--currency", choices=[Currency.USD, Currency.ARS])
        parser.add_argument("--price-min", type=float)
        parser.add_argument("--price-max", type=float)
        parser.add_argument("--no-min-price", action="store_true")
        parser.add_argument("--no-max-price", action="store_true")
        parser.add_argument("--m2-min", type=float)
        parser.add_argument("--m2-max", type=float)

    def handle(self, *args, **opts):
        base = SearchCriteria.objects.filter(enabled=True).first()
        # Build an UNSAVED criteria from the stored one (or defaults) + overrides.
        crit = SearchCriteria(
            operation_type=opts.get("operation") or (base.operation_type if base else Operation.SALE),
            price_currency=opts.get("currency") or (base.price_currency if base else Currency.USD),
            neighborhoods=opts.get("neighborhood") or (base.neighborhoods if base else []),
            price_min=base.price_min if base else None,
            price_max=base.price_max if base else None,
            m2_min=base.m2_min if base else None,
            m2_max=base.m2_max if base else None,
            property_types=base.property_types if base else [],
            rooms_min=base.rooms_min if base else None,
            rooms_max=base.rooms_max if base else None,
        )
        if opts.get("price_min") is not None:
            crit.price_min = opts["price_min"]
        if opts.get("price_max") is not None:
            crit.price_max = opts["price_max"]
        if opts["no_min_price"]:
            crit.price_min = None
        if opts["no_max_price"]:
            crit.price_max = None
        if opts.get("m2_min") is not None:
            crit.m2_min = opts["m2_min"]
        if opts.get("m2_max") is not None:
            crit.m2_max = opts["m2_max"]

        self.stdout.write(self.style.WARNING(
            f"Effective filter (NOT saved): op={crit.operation_type} "
            f"neighborhoods={crit.neighborhoods or 'any'} "
            f"price={crit.price_min}-{crit.price_max} {crit.price_currency} "
            f"m2={crit.m2_min}-{crit.m2_max}"
        ))

        matches, tally = [], Counter()
        qs = (
            Listing.objects.filter(
                status__in=[ListingStatus.ACTIVE, ListingStatus.RESERVED]
            )
            .select_related("site")
            .prefetch_related("observations")
        )
        for listing in qs:
            obs = listing.observations.first()
            if not obs:
                continue
            reason = exclusion_reason(crit, listing, obs)
            if reason is None:
                matches.append((listing, obs))
            else:
                tally[reason] += 1

        matches.sort(key=lambda m: (
            compute_cost_per_m2(m[1].usd_price, m[1].match_m2) is None,
            compute_cost_per_m2(m[1].usd_price, m[1].match_m2) or 0,
        ))
        self.stdout.write(self.style.SUCCESS(f"\n{len(matches)} match(es):"))
        for listing, obs in matches:
            price = f"USD {obs.usd_price:.0f}" if obs.usd_price is not None else "—"
            approx = " (approx.)" if obs.converted else ""
            m2 = f"{obs.match_m2 or '—'} {obs.surface_kind}"
            cost_per_m2 = compute_cost_per_m2(obs.usd_price, obs.match_m2)
            cost = (f"USD {cost_per_m2:.0f}/m² {obs.surface_kind}" if cost_per_m2 is not None else "—")
            flag = " [RESERVED]" if listing.status == ListingStatus.RESERVED else ""
            seen_mark = "[seen]" if listing.seen else "[ ]"
            first_seen = f"{listing.first_seen:%Y-%m-%d} ({days_ago_label(listing.first_seen)})"
            self.stdout.write(
                f"  {seen_mark} {listing.operation_type}{flag} | {price}{approx} | {cost} | {listing.property_type} | "
                f"{listing.neighborhood} | {listing.address_block or '(no address)'} | "
                f"{m2} | rooms={obs.rooms} | first seen {first_seen} | {listing.site.name} "
                f"| by {listing.source_agency}\n"
                f"      {listing.canonical_url}"
            )

        if tally:
            self.stdout.write("\nExcluded by rule (first failing):")
            for reason, count in sorted(tally.items(), key=lambda kv: -kv[1]):
                self.stdout.write(f"  {reason}: {count}")
        self.stdout.write("\n(read-only — stored SearchCriteria unchanged)")
