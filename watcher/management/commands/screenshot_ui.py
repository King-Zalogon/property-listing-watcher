"""Screenshot every UI page (demo data, throwaway DB) and audit the result.

    python manage.py screenshot_ui                       # desktop+mobile, dark+light
    python manage.py screenshot_ui --pages matches sites --viewports mobile
    python manage.py screenshot_ui --scenarios demo empty

Output: screenshots/<scenario>/<page>--<viewport>--<theme>.png plus
screenshots/report.md (automated findings). Needs the dev extras:
``pip install -r requirements-dev.txt && python -m playwright install chromium``.
"""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from watcher.devtools.screenshots import PAGES, SCENARIOS, TARGETS, THEMES, VIEWPORTS, WEB_PAGES, capture


class Command(BaseCommand):
    help = "Capture UI screenshots with demo data and run design/accessibility checks."

    def add_arguments(self, parser):
        parser.add_argument("--out", default=str(settings.BASE_DIR / "screenshots"),
                            help="Output folder (wiped first). Default: ./screenshots")
        parser.add_argument("--target", choices=TARGETS, default="local",
                            help="local = the Django UI; web = the web viewer (web/) on the "
                                 "local Supabase emulator.")
        parser.add_argument("--pages", nargs="+", choices=sorted(set(PAGES) | set(WEB_PAGES)))
        parser.add_argument("--viewports", nargs="+", choices=list(VIEWPORTS),
                            default=["desktop", "mobile"])
        parser.add_argument("--themes", nargs="+", choices=list(THEMES), default=list(THEMES))
        parser.add_argument("--scenarios", nargs="+", choices=list(SCENARIOS), default=["demo"],
                            help="demo = populated data; empty = empty states.")
        parser.add_argument("--no-audit", action="store_true", help="Screenshots only.")
        parser.add_argument("--compare", metavar="DIR",
                            help="Pixel-diff against an earlier output folder (e.g. captured on "
                                 "main) and list changed pages in the report.")
        parser.add_argument("--strict", action="store_true",
                            help="Exit non-zero if any automated finding is reported.")

    def handle(self, *args, **opts):
        try:
            shots = capture(settings.BASE_DIR, opts["out"], pages=opts["pages"],
                            viewports=opts["viewports"], themes=opts["themes"],
                            scenarios=opts["scenarios"], audit=not opts["no_audit"],
                            log=self.stdout.write, compare_to=opts["compare"],
                            target=opts["target"])
        except RuntimeError as exc:
            raise CommandError(str(exc)) from exc
        issues = sum(s.issue_count for s in shots)
        style = self.style.WARNING if issues else self.style.SUCCESS
        self.stdout.write(style(f"{len(shots)} screenshot(s), {issues} finding(s). "
                                f"See {opts['out']}/report.md"))
        if opts["compare"]:
            changed = [s for s in shots if s.visual in ("changed", "new")]
            self.stdout.write(f"{len(changed)} screenshot(s) differ from {opts['compare']}.")
        if opts["strict"] and issues:
            raise CommandError(f"{issues} UI finding(s) reported (--strict).")
