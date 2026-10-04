"""Batch-onboard a list of reconnaissance-cleared candidate sites.

    python manage.py add_sites_batch --config batch_candidates.yaml
    python manage.py add_sites_batch --config batch_candidates.yaml --auto-approve

Generalizes what a human running ``add_site`` one at a time already does: for
each candidate, fetch robots.txt, detect the platform (or fall back to a
provided hint), resolve an adapter (existing dedicated adapter, a reusable
platform preset, or a hand-authored per-host spec), dry-run it, and with
``--auto-approve`` persist AND ENABLE it when the crawl passes the objective quality
gates (services/site_quality; Issue #108). Enabled config-driven sites start on
probation: their first runs are re-checked and their alerts held. Candidates that fail
the gates are reported with the reasons and nothing is saved for them. Every candidate
gets its own status line rather than one pass/fail for the whole batch, and nothing here
ever overrides a robots.txt disallow.
"""
import re
from urllib.parse import urljoin

import yaml
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from watcher.fetch.fetcher import RobotsDisallowed, SiteClient, build_fetcher
from watcher.management.commands.add_site import Command as AddSiteCommand
from watcher.models import Platform, Site, SiteConfig, SiteHealth
from watcher.platforms.detector import detect_platform
from watcher.platforms.presets import preset_for
from watcher.platforms.registry import resolve_adapter
from watcher.platforms.site_specs import spec_for_host
from watcher.services import crawl_lock, preflight, site_quality
from watcher.services.site_identity import find_existing_site

# Fingerprints of known shared multi-agency data sources. A site matching one
# of these almost certainly re-publishes listings that other agencies on the
# same network also publish -- flagged for human dedup review, never resolved
# here (kickstart guardrail: never auto-resolve duplicates).
_NETWORK_FINGERPRINTS = {
    "sistema.som.com.ar": "SOM (Servicio de Ofertas Multiples) network",
}

# Hosts recon confirmed have selectors but are blocked by a genuine engine gap
# (not a missing selector/preset) -- surfaced verbatim so the report doesn't
# mislabel an engine limitation as "needs wrapper induction".
_KNOWN_ENGINE_LIMITATIONS = {
    "ccacciapropiedades.com.ar": (
        "card selectors confirmed (a[href^='ficha.aspx'], div.prop-valor, "
        "div.prop-desc-tipo, div.prop-desc-dir x2), but pagination is ASP.NET "
        "__doPostBack-driven, not a plain GET URL -- GenericConfigAdapter has no "
        "POST-pagination support. Enumerating only page 1 would silently mark "
        "the crawl 'complete' and incorrectly delist real page-2+ listings. "
        "Needs a POST-capable pagination mode (engine work) before onboarding, "
        "not wrapper induction/LLM."
    ),
}


def _host_of(url):
    return re.sub(r"^https?://(www\.)?", "", url).split("/")[0].lower()


def _has_structured_data(html):
    low = (html or "").lower()
    return "application/ld+json" in low and (
        "realestatelisting" in low or "product" in low
    )


class Command(BaseCommand):
    help = "Dry-run (and optionally persist and enable, if the quality gates pass) a batch of candidate sites."

    def add_arguments(self, parser):
        parser.add_argument("--config", required=True, help="Path to a YAML list of {name, url, platform_hint}.")
        parser.add_argument(
            "--auto-approve", action="store_true",
            help="Persist and ENABLE the candidates that pass every quality gate (on probation); "
                 "the rest are reported as needs-review and nothing is saved for them.",
        )

    def handle(self, *args, **options):
        preflight.require_migrated()
        candidates = self._load_config(options["config"])
        auto_approve = options["auto_approve"]
        try:
            with crawl_lock.hold("add_sites_batch"):  # Issue #60: one crawl at a time
                rows = self._run(candidates, auto_approve)
        except crawl_lock.CrawlBusy as exc:
            crawl_lock.busy_exit(self, exc)
        self._print_report(rows)

    def _run(self, candidates, auto_approve):
        rows = []
        fetcher = build_fetcher()
        total = len(candidates)
        try:
            for i, cand in enumerate(candidates, 1):
                # Sites are crawled one at a time with a >=5 s gap, so a batch takes minutes:
                # say what is happening instead of staying silent until the final report.
                self.stdout.write(f"[{i}/{total}] {cand.get('name') or cand.get('url')} ...")
                self.stdout.flush()
                try:
                    rows.append(self._process_one(cand, fetcher, auto_approve))
                except KeyboardInterrupt:
                    self.stdout.write(self.style.WARNING(
                        f"\nInterrupted after {len(rows)} of {total} site(s); report for those so far:"))
                    break
                self.stdout.write(f"    -> {rows[-1]['status']}")
        finally:
            fetcher.close()
        return rows

    def _load_config(self, path):
        try:
            with open(path, encoding="utf-8") as fh:
                data = yaml.safe_load(fh) or []
        except OSError as exc:
            raise CommandError(f"Could not read config {path}: {exc}") from exc
        if not isinstance(data, list):
            raise CommandError("Config must be a YAML list of {name, url, platform_hint} entries.")
        for i, entry in enumerate(data):
            if not isinstance(entry, dict) or "url" not in entry:
                raise CommandError(f"Entry #{i} is missing a required 'url' field.")
            if not isinstance(entry.get("site_config") or {}, dict):
                raise CommandError(f"Entry #{i}: 'site_config' must be a mapping.")
        return data

    def _process_one(self, cand, fetcher, auto_approve):
        name = cand.get("name") or _host_of(cand["url"])
        base_url = cand["url"].rstrip("/")
        hint = (cand.get("platform_hint") or "").strip().lower()
        row = {"name": name, "url": base_url, "platform": "", "status": "", "reason": "", "network_note": ""}

        if find_existing_site(base_url) is not None:  # www/apex, scheme and case do not make a new site (#128)
            row["status"] = "skipped"
            row["reason"] = "a Site with this base_url already exists"
            return row

        site = Site(name=name, base_url=base_url, platform=Platform.OTHER)
        # Optional per-site adapter settings (e.g. Tokko's
        # ``tokko_category_path: /comprar`` for a site whose catalog isn't at
        # /Venta, Issue #71), applied before the dry-run and kept on save.
        site.site_config = dict(cand.get("site_config") or {})
        try:
            client = SiteClient(fetcher, site)
        except Exception as exc:  # network trouble resolving robots.txt itself
            row["status"] = "rejected"
            row["reason"] = f"could not resolve robots.txt: {exc}"
            return row

        try:
            resp = client.get(base_url)
        except RobotsDisallowed:
            row["status"] = "rejected"
            row["reason"] = "robots.txt disallows the homepage"
            return row
        except Exception as exc:
            row["status"] = "rejected"
            row["reason"] = f"homepage fetch failed: {exc}"
            return row
        if resp.status_code != 200:
            row["status"] = "rejected"
            row["reason"] = f"homepage returned HTTP {resp.status_code}"
            return row

        html = resp.text
        for fingerprint, label in _NETWORK_FINGERPRINTS.items():
            if fingerprint in html:
                row["network_note"] = f"shares data source with {label} -- watch for cross-agency duplicates"

        platform = detect_platform(html)
        row["platform"] = platform
        site.platform = platform

        spec, origin, used_user_id = self._resolve_spec(platform, hint, site, client, html)
        if spec is not None and platform in (Platform.TOKKO, Platform.PIXEL):
            # A manual/preset spec overrode a Tokko/Pixel fingerprint false-
            # positive (e.g. Guimat's photos happen to be Tokkobroker-hosted).
            # Persist as OTHER so future scheduled crawls (which resolve via
            # site.platform alone, no spec override) still use this SiteConfig
            # instead of silently reverting to the wrong dedicated adapter.
            site.platform = platform = Platform.OTHER
            row["platform"] = platform
        if spec is None and platform not in (Platform.TOKKO, Platform.PIXEL):
            row["status"] = "needs-review"
            host = _host_of(base_url)
            row["reason"] = _KNOWN_ENGINE_LIMITATIONS.get(host) or self._ladder_hint(html)
            return row
        if platform == Platform.PIXEL and used_user_id is None:
            row["status"] = "needs-review"
            row["reason"] = "Pixel platform detected but no user_id found on the homepage"
            return row

        # Never override robots for the actual crawl paths, even after a spec matched.
        blocked = self._blocked_index_urls(site, client, spec)
        if blocked:
            row["status"] = "rejected"
            row["reason"] = f"robots.txt disallows: {', '.join(blocked)}"
            return row

        adapter = resolve_adapter(site, client, spec=spec)
        try:
            result = adapter.crawl()
        except RobotsDisallowed as exc:
            row["status"] = "rejected"
            row["reason"] = f"robots.txt disallows a path reached mid-crawl: {exc}"
            return row
        except Exception as exc:
            row["status"] = "needs-review"
            row["reason"] = f"crawl raised: {exc}"
            return row
        if result.anomaly:
            row["status"] = "needs-review"
            row["reason"] = f"parse anomaly: {result.note}"
            return row
        if not result.listings:
            row["status"] = "needs-review"
            row["reason"] = result.note or "zero listings parsed"
            return row

        row["reason"] = (
            f"{len(result.listings)} listings parsed, {result.pages_fetched} page(s), "
            f"complete={result.complete}"
        )
        # The same objective gates as add_site --auto-approve (Issue #108): a site that
        # passes is enabled (on probation) without anyone looking at it; one that does not
        # is reported with the reasons and nothing is saved.
        failures = AddSiteCommand()._gate_failures(platform, result, base_url)
        if failures:
            row["status"] = "needs-review"
            row["reason"] += "; not enabled: " + "; ".join(failures)
            return row
        if not auto_approve:
            row["status"] = "dry-run-ok"
            return row

        probation = self._persist(site, spec, origin, used_user_id)
        row["status"] = "added"
        row["reason"] += f"; enabled on probation ({site_quality.PROBATION_RUNS} runs)" if probation else "; enabled"
        return row

    def _resolve_spec(self, platform, hint, site, client, html):
        """Returns (spec_or_None, origin, used_user_id). ``spec`` stays None
        for Tokko/Pixel (dedicated adapters, no SiteConfig needed).

        A hand-verified per-host spec always wins, even over a Tokko/Pixel/
        preset fingerprint match: fingerprints are heuristic (e.g. Guimat's
        page references the Tokkobroker image CDN for photo hosting only,
        which false-positives detect_platform as TOKKO), whereas a per-host
        spec in site_specs.py was verified against this exact domain.
        """
        host_spec = spec_for_host(_host_of(site.base_url))
        if host_spec is not None:
            return host_spec, SiteConfig.Origin.MANUAL, None

        if platform == Platform.TOKKO:
            return None, None, None
        if platform == Platform.PIXEL:
            m = re.search(r"user_id=(\d+)", html)
            if not m:
                return None, None, None
            site.site_config = {**(site.site_config or {}), "user_id": m.group(1)}
            return None, None, m.group(1)

        preset = preset_for(platform)
        if preset is None and platform == Platform.OTHER and hint:
            preset = preset_for(hint)
        if preset is not None:
            return preset, SiteConfig.Origin.PRESET, None

        return None, None, None

    def _blocked_index_urls(self, site, client, spec):
        if spec is None:
            return []
        if spec.get("api"):  # a JSON search API: the endpoint itself must be allowed by robots.txt
            api_url = urljoin(site.base_url, spec["api"]["url"])
            return [] if client.robots.allowed(api_url) else [spec["api"]["url"]]
        blocked = []
        for idx in spec.get("enumeration", {}).get("index_urls", []):
            url = urljoin(site.base_url, idx)
            if not client.robots.allowed(url):
                blocked.append(idx)
        return blocked

    def _ladder_hint(self, html):
        if _has_structured_data(html):
            return (
                "structured data (JSON-LD) present but no extractor implemented -- "
                "needs a 'structured' SiteConfig authored by hand, not auto-built"
            )
        return (
            "no preset or manual spec match; needs onboarding ladder rung 3 "
            "(wrapper induction) or rung 4 (local LLM) -- not auto-escalated, "
            "requires human review"
        )

    @transaction.atomic  # a failure must not leave a Site without its health/config rows
    def _persist(self, site, spec, origin, used_user_id):
        site.enabled = True  # only reached when every quality gate passed
        if used_user_id:
            site.site_config = {**(site.site_config or {}), "user_id": used_user_id}
        site.save()
        health, _ = SiteHealth.objects.get_or_create(site=site)
        probation = spec is not None or site.platform == Platform.OTHER
        if probation:
            health.probation_runs_left = site_quality.PROBATION_RUNS
            health.save(update_fields=["probation_runs_left"])
        if spec is not None:
            SiteConfig.objects.create(
                site=site,
                source_type=spec.get("source_type", SiteConfig.SourceType.SELECTORS),
                selector_origin=origin or SiteConfig.Origin.MANUAL,
                spec=spec,
                notes=spec.get("notes", ""),
            )
        return probation

    def _print_report(self, rows):
        self.stdout.write("")
        for r in rows:
            style = {
                "added": self.style.SUCCESS,
                "dry-run-ok": self.style.SUCCESS,
                "needs-review": self.style.WARNING,
                "rejected": self.style.ERROR,
                "skipped": self.style.WARNING,
            }.get(r["status"], self.style.NOTICE)
            self.stdout.write(style(f"[{r['status']:>12}] {r['name']} ({r['url']})"))
            if r["platform"]:
                self.stdout.write(f"               platform={r['platform']}")
            if r["reason"]:
                self.stdout.write(f"               {r['reason']}")
            if r["network_note"]:
                self.stdout.write(self.style.WARNING(f"               flag: {r['network_note']}"))
        counts = {}
        for r in rows:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        summary = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
        self.stdout.write(f"\n{len(rows)} candidate(s): {summary}")
