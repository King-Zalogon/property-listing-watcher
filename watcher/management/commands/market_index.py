"""Rebuild the weekly market index per barrio (Issue #234) and print the latest week. Offline."""
from django.core.management.base import BaseCommand

from watcher.market.index import MIN_N, rebuild


def _usd(v):
    return "—" if v is None else f"{v:,.0f}".replace(",", ".")


def _pct(v):
    return "—" if v is None else f"{v:.0%}"


class Command(BaseCommand):
    help = "Recompute the weekly market index per barrio from stored listings (offline) and print the latest week."

    def add_arguments(self, parser):
        parser.add_argument("--weeks", type=int, default=12, help="Weeks to (re)compute (default 12).")
        parser.add_argument("--kinds", action="store_true", help="Also print barrio × kind rows.")

    def handle(self, *args, weeks, kinds, **options):
        rows = rebuild(weeks)
        if not rows:
            self.stdout.write("No sale homes with a barrio in the stored data yet.")
            return
        last = max(r.week_end for r in rows)
        shown = sorted((r for r in rows if r.week_end == last and (kinds or not r.kind)),
                       key=lambda r: (-r.active, r.barrio, r.kind))
        self.stdout.write(f"{len(rows)} rows for {weeks} week(s); week ending {last:%Y-%m-%d} "
                          f"(medians need >= {MIN_N} units):")
        self.stdout.write(f"  {'barrio':24} {'kind':12} {'live':>5} {'USD/m²':>7} {'p25–p75':>13} "
                          f"{'new':>4} {'gone':>4} {'cut':>5} {'DOM':>5}")
        for r in shown:
            band = f"{_usd(r.usd_m2_p25)}–{_usd(r.usd_m2_p75)}" if r.usd_m2_p25 is not None else "—"
            dom = "—" if r.dom_median_days is None else f"{r.dom_median_days:.0f}d"
            self.stdout.write(f"  {r.barrio[:24]:24} {r.kind or 'all':12} {r.active:5} {_usd(r.usd_m2_median):>7} "
                              f"{band:>13} {r.new:4} {r.removed:4} {_pct(r.cut_share):>5} {dom:>5}")
