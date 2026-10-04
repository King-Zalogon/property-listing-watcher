"""Onboard a new site: detect platform, propose a SiteConfig, dry-run it live
(zero DB writes) so the user can validate parsing, then either persist the
Site + SiteConfig **disabled** for manual review, or (if a clean run passes
every auto-approve gate) persist it already **enabled**.

    python manage.py add_site https://elitepropiedades.com.ar/                 # dry-run
    python manage.py add_site https://elitepropiedades.com.ar/ --save          # persist (disabled)
    python manage.py add_site https://elitepropiedades.com.ar/ --auto-approve  # persist+enable if gates pass

--auto-approve only ever skips the manual "review then enable" step. It never
bypasses robots.txt (SiteClient enforces it on every request regardless of
flags) or the rate limiter, and it never touches an already-existing Site.
"""
import re

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from watcher.fetch.fetcher import SiteClient, build_fetcher
from watcher.models import Platform, Site, SiteConfig, SiteHealth
from watcher.platforms.detector import detect_platform
from watcher.platforms.presets import preset_for
from watcher.platforms.registry import resolve_adapter
from watcher.services import crawl_lock, preflight, site_quality
from watcher.services.site_identity import find_existing_site

_XINTEL_INM_RE = re.compile(r"""['"]inm['"]\s*:\s*['"]([A-Za-z0-9]+)['"]""")
_XINTEL_APIKEY_RE = re.compile(r"""['"]apiK['"]\s*:\s*['"]([A-Za-z0-9]+)['"]""")

# Fields (besides a real price) counted for auto-approve gate 4's "at least
# 3 other populated minimal fields" fallback, when the price is null/Consultar.
_OTHER_MINIMAL_FIELDS = (
    "property_type", "neighborhood", "address_block", "covered_m2", "total_m2", "rooms",
)


def _host_variants(base_url):
    """Both host forms of a base URL (apex + www), with and without a slash."""
    if "://www." in base_url:
        other = base_url.replace("://www.", "://", 1)
    else:
        other = base_url.replace("://", "://www.", 1)
    return [base_url, base_url + "/", other, other + "/"]


class Command(BaseCommand):
    help = ("Detect a site's platform, dry-run a proposed config, optionally persist it "
            "(disabled, or enabled if --auto-approve gates pass).")

    def add_arguments(self, parser):
        parser.add_argument("base_url")
        parser.add_argument("--name", help="Site name (defaults to the host).")
        parser.add_argument("--save", action="store_true", help="Persist Site+SiteConfig (disabled).")
        parser.add_argument(
            "--auto-approve", action="store_true",
            help="Persist Site+SiteConfig and enable immediately, but only if the dry-run "
                 "passes every quality gate (complete enumeration, listings with real minimal "
                 "fields, plausible prices, links on the site's own host, a location on most "
                 "listings). Config-driven sites start on probation. Writes nothing on "
                 "gate failure.",
        )

    def handle(self, *args, **options):
        preflight.require_migrated()
        if options["save"] and options["auto_approve"]:
            raise CommandError("Use either --save or --auto-approve, not both.")

        base_url = options["base_url"].rstrip("/")
        # Match either host form: the public roster normalizes `www.` away, so a
        # site stored under its www host must still count as already-known.
        if find_existing_site(base_url) is not None:
            raise CommandError(f"A site with base_url {base_url} already exists.")

        try:
            with crawl_lock.hold("add_site"):  # Issue #60: one crawl at a time
                self._onboard(base_url, options)
        except crawl_lock.CrawlBusy as exc:
            crawl_lock.busy_exit(self, exc)

    def _onboard(self, base_url, options):
        host = re.sub(r"^https?://(www\.)?", "", base_url).split("/")[0]
        name = options["name"] or host

        fetcher = build_fetcher()
        try:
            # Transient (unsaved) Site -> robots respected, but no DB writes.
            site = Site(name=name, base_url=base_url, platform=Platform.OTHER)
            resp, base_url, client = self._get_homepage(fetcher, site, base_url)
            if resp.status_code != 200:
                raise CommandError(f"Homepage returned HTTP {resp.status_code}")
            platform = detect_platform(resp.text)
            site.platform = platform
            self.stdout.write(self.style.SUCCESS(f"platform={platform}"))

            spec = preset_for(platform)
            adapter, site_config_override = self._build_adapter(site, client, platform, spec, resp.text)
            if adapter is None:
                self._report_unsupported(platform, resp.text)
                return

            result = adapter.crawl()
            self._print_dry_run(result)

            if options["auto_approve"]:
                self._handle_auto_approve(site, spec, platform, site_config_override, result)
            elif options["save"]:
                self._persist(site, spec, site_config_override, enabled=False)
                self.stdout.write(self.style.SUCCESS(
                    f"\nSaved '{site.name}' DISABLED. Review in admin, then set enabled=True to crawl."
                ))
            else:
                self.stdout.write(
                    "\nDry-run only (no DB writes). Re-run with --save to persist (disabled), "
                    "or --auto-approve to persist+enable if the quality gates pass."
                )
        finally:
            fetcher.close()

    def _get_homepage(self, fetcher, site, base_url):
        """Fetch the homepage, retrying once on the `www.` host.

        The public roster normalizes URLs by stripping `www.` (stable matching),
        but plenty of agencies' TLS certs / DNS only cover the www host -- the
        apex then fails (SSL hostname mismatch / NXDOMAIN) even though the site
        is perfectly reachable. Retry once with www before giving up, and adopt
        whichever host actually answers as the site's base_url.
        """
        client = SiteClient(fetcher, site)
        try:
            return client.get(base_url), base_url, client
        except Exception as exc:
            if "://www." in base_url:
                raise
            alt = base_url.replace("://", "://www.", 1)
            self.stdout.write(self.style.WARNING(
                f"{base_url} unreachable ({type(exc).__name__}); retrying {alt}"
            ))
            site.base_url = alt
            client = SiteClient(fetcher, site)  # robots.txt for the www host
            return client.get(alt), alt, client

    def _build_adapter(self, site, client, platform, spec, html):
        site_config_override = None
        if spec is None and platform == Platform.PIXEL:
            m = re.search(r"user_id=(\d+)", html)
            if not m:
                return None, site_config_override
            site_config_override = {"user_id": m.group(1)}
            site.site_config = site_config_override
        elif spec is None and platform == Platform.XINTEL:
            inm_m = _XINTEL_INM_RE.search(html)
            key_m = _XINTEL_APIKEY_RE.search(html)
            if not inm_m or not key_m:
                return None, site_config_override
            site_config_override = {"inm": inm_m.group(1), "apiK": key_m.group(1)}
            site.site_config = site_config_override
        return resolve_adapter(site, client, spec=spec), site_config_override

    def _report_unsupported(self, platform, html):
        has_jsonld = "application/ld+json" in html
        has_wp_rest = "/wp-json/" in html
        self.stdout.write(self.style.WARNING(
            f"No preset for platform '{platform}'. Onboarding ladder next steps:"
        ))
        self.stdout.write(f"  - JSON-LD present on homepage: {has_jsonld}")
        self.stdout.write(f"  - WordPress REST hint present: {has_wp_rest}")
        self.stdout.write(
            "  - If structured data exists, author a 'structured' SiteConfig; else use "
            "wrapper induction (watcher.onboarding.induction) from an example page, "
            "the local-LLM proposer (watcher.onboarding.llm), or hand-author selectors."
        )

    def _print_dry_run(self, result):
        if result.anomaly:
            self.stdout.write(self.style.ERROR(f"Parse anomaly: {result.note}"))
            return
        self.stdout.write(self.style.SUCCESS(
            f"enumerated={len(result.listings)} pages={result.pages_fetched} complete={result.complete}"
        ))
        for pl in result.listings[:8]:
            price = f"{pl.native_currency} {pl.native_price}" if pl.native_price else "—"
            m2 = f"{pl.covered_m2 or pl.total_m2 or '—'} {pl.surface_kind}"
            self.stdout.write(
                f"  [{pl.publication_id}] {pl.operation_type} | {price} | {pl.property_type} | "
                f"{pl.neighborhood} | {m2} | rooms={pl.rooms}\n      {pl.canonical_url}"
            )
        if result.note:
            self.stdout.write(f"  note: {result.note}")

    # --- --auto-approve ------------------------------------------------------

    def _handle_auto_approve(self, site, spec, platform, site_config_override, result):
        failures = self._gate_failures(platform, result, site.base_url)
        if failures:
            self.stdout.write(self.style.ERROR("\nAuto-approve gates failed (nothing written):"))
            for reason in failures:
                self.stdout.write(f"  - {reason}")
            return
        self._persist(site, spec, site_config_override, enabled=True)
        self.stdout.write(self.style.SUCCESS(
            f"\nAuto-approved and enabled: {site.name} — {len(result.listings)} listings, platform={platform}"
        ))

    def _gate_failures(self, platform, result, base_url=""):
        """Return every failing gate's reason; empty list == all gates pass.

        Gate 1 used to be "the platform must be a known one", which sent every config-driven
        site to a human. It is now the objective quality assessment (Issue #108,
        services/site_quality): the mistakes a human would catch (wrong currency, wrong id or
        link selector, no location) are caught by checks, and an enabled site is then kept
        on probation. Known platforms need only one listing to judge; others need three.
        """
        failures = []
        if not result.complete:
            failures.append(
                "gate 2 (complete enumeration): crawl did not reach the complete-enumeration "
                f"signal (note: {result.note or 'none'})"
            )
        if len(result.listings) < 1:
            failures.append("gate 3 (listing count): zero listings parsed")
        elif not any(self._listing_has_real_minimal_fields(pl) for pl in result.listings):
            failures.append(
                "gate 4 (real minimal fields): no parsed listing has a non-null "
                "publication_id + canonical_url plus either a real price or >=3 other "
                "populated minimal fields"
            )
        else:
            minimum = 1 if platform != Platform.OTHER else site_quality.MIN_LISTINGS
            report = site_quality.assess(
                [pl for pl in result.listings if pl.has_core_fields()], base_url, min_listings=minimum)
            failures.extend(f"gate 1 (quality): {reason}" for reason in report.failures)
        return failures

    @staticmethod
    def _listing_has_real_minimal_fields(pl):
        if not pl.publication_id or not pl.canonical_url:
            return False
        if pl.native_price is not None:
            return True
        # Consultar/null price is acceptable if the parser is clearly working
        # otherwise -- at least 3 other minimal fields must be populated.
        populated = sum(
            1 for name in _OTHER_MINIMAL_FIELDS
            if getattr(pl, name, None) not in (None, "")
        )
        return populated >= 3

    @transaction.atomic  # a failure must not leave a Site without its health/config rows
    def _persist(self, site, spec, site_config_override, enabled):
        site.enabled = enabled
        if site_config_override:
            site.site_config = site_config_override
        site.save()
        health, _ = SiteHealth.objects.get_or_create(site=site)
        if enabled and (spec is not None or site.platform == Platform.OTHER):
            # Config-driven sites are the less proven path: their first runs are re-checked
            # against the quality gates and their alerts held (services/site_quality).
            health.probation_runs_left = site_quality.PROBATION_RUNS
            health.save(update_fields=["probation_runs_left"])
        if spec is not None:
            SiteConfig.objects.create(
                site=site,
                source_type=spec.get("source_type", SiteConfig.SourceType.SELECTORS),
                # Synthesized specs (onboarding/synth.py) are induced, not a preset.
                selector_origin=(SiteConfig.Origin.INDUCED if spec.get("synthesized")
                                 else SiteConfig.Origin.PRESET),
                spec=spec,
            )
