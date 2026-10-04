"""Propose a replacement scraper config for a site paused by a parse anomaly, or gone stale.

A layout change pauses a site (ingest, kickstart §6), and a catalog that moved just stops producing
listings (the STALE alert). run_watch then asks the
config synthesizer (onboarding/synth.py) for a new config from the live pages,
using the run's shared Fetcher (robots.txt + the >=5s gap still apply), and
verifies it with a dry-run crawl. A proposal is kept only if it still finds
most of the listings already stored for the site, so applying it can't turn
the whole catalog into "new" listings and delist the old ones.

A proposal that passes the objective gates (complete crawl, services/site_quality ok, finds >= 80%
of the stored listings) is applied automatically and the site resumes on probation (Issue #131);
any other waits for the user, who applies or dismisses it from the Matches page banner.
"""
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from ..fetch.fetcher import SiteClient
from ..models import ConfigProposal, ListingStatus, Platform, SiteConfig, SiteHealth
from ..onboarding.synth import synthesize_site
from ..platforms.generic import GenericConfigAdapter
from . import site_quality
from .health_alerts import is_stale

# A paused site whose repair found nothing is looked at again after this long.
RETRY_AFTER = timedelta(days=3)
# A dismissed proposal isn't offered again for this long.
QUIET_AFTER_DISMISS = timedelta(days=14)
# Share of the site's stored active listings a proposal must find again.
MIN_FOUND_AGAIN = 0.5
# A proposal is applied without a click only when it also finds at least this share of the listings
# already stored (so ids don't change and nothing is mass-delisted) and passes the quality gates.
AUTO_APPLY_FOUND_AGAIN = 0.8
# Platform adapters a generated config replaces (the site becomes config-driven).
_CODE_ADAPTERS = {Platform.TOKKO, Platform.PIXEL, Platform.XINTEL}


def needs_repair(site, now=None):
    """Paused by a parse anomaly, or enabled but stale (no success within STALE_HOURS: a catalog that
    404s or moved never raises an anomaly, it just stops producing listings)."""
    now = now or timezone.now()
    health = SiteHealth.objects.filter(site=site).first()
    broken = bool(health) and (health.paused or is_stale(health, now, settings.WATCHER["STALE_HOURS"]))
    if not (site.enabled and broken):
        return False
    if site.config_proposals.filter(status=ConfigProposal.Status.PENDING).exists():
        return False
    if site.config_proposals.filter(status=ConfigProposal.Status.DISMISSED,
                                    decided_at__gt=now - QUIET_AFTER_DISMISS).exists():
        return False
    return health.repair_checked_at is None or health.repair_checked_at < now - RETRY_AFTER


def propose_repair(site, fetcher):
    """Look for a working config; returns (ConfigProposal | None, message)."""
    SiteHealth.objects.filter(site=site).update(repair_checked_at=timezone.now())
    client = SiteClient(fetcher, site)
    resp = client.get(site.base_url)
    if resp.status_code != 200:
        return None, f"homepage returned HTTP {resp.status_code}"
    spec, _score, page_url = synthesize_site(client, site.base_url, resp.text)
    if spec is None:
        return None, "no listing cards recognisable on the homepage or its catalog pages"
    result = GenericConfigAdapter(site, client, spec=spec).crawl()
    if result.anomaly or not result.listings:
        return None, f"generated config did not survive a crawl ({result.note or 'no listings'})"
    known = set(site.listings.filter(status__in=[ListingStatus.ACTIVE, ListingStatus.RESERVED])
                .values_list("publication_id", flat=True))
    found = {pl.publication_id for pl in result.listings}
    again = len(known & found)
    if known and again < MIN_FOUND_AGAIN * len(known):
        return None, (f"generated config finds only {again} of the {len(known)} listings already "
                      "stored (listing IDs would change); not proposed")
    proposal = ConfigProposal.objects.create(
        site=site, spec=spec, listings=len(result.listings),
        with_price=sum(1 for pl in result.listings if pl.native_price is not None),
        known=len(known), found_again=again, complete=result.complete, page_url=page_url or "")
    # Not stored: what the objective gates said about the crawl behind this proposal.
    proposal.quality = site_quality.assess(
        [pl for pl in result.listings if pl.has_core_fields()], site.base_url)
    return proposal, (f"replacement config proposed: {proposal.listings} listings, "
                      f"{again} of {len(known)} already known")


def safe_to_auto_apply(proposal):
    """True when no human is needed: complete crawl, quality gates ok, and the new config finds almost
    everything already stored. A proposal that did not come from ``propose_repair`` is never safe."""
    quality = getattr(proposal, "quality", None)
    if quality is None or not quality.ok or not proposal.complete:
        return False
    return proposal.known == 0 or proposal.found_again >= AUTO_APPLY_FOUND_AGAIN * proposal.known


def apply_proposal(proposal):
    """Install the proposed config and resume the site."""
    site, now = proposal.site, timezone.now()
    with transaction.atomic():
        cfg = SiteConfig.objects.filter(site=site).first() or SiteConfig(site=site)
        previous = f"{site.platform} adapter" if site.platform in _CODE_ADAPTERS and not cfg.pk \
            else f"{cfg.selector_origin} config"
        cfg.spec = proposal.spec
        cfg.source_type = SiteConfig.SourceType.SELECTORS
        cfg.selector_origin = SiteConfig.Origin.INDUCED
        cfg.notes = (cfg.notes + "\n" if cfg.notes else "") + \
            f"{now:%Y-%m-%d}: replaced the {previous} after a parse anomaly (generated config)."
        cfg.save()
        if site.platform in _CODE_ADAPTERS:
            site.platform = Platform.OTHER   # build_adapter now uses the SiteConfig
            site.save(update_fields=["platform"])
        SiteHealth.objects.filter(site=site).update(
            paused=False, parse_anomaly=False, expected_fields_present=True, note="",
            probation_runs_left=site_quality.PROBATION_RUNS)   # a new config is unproven again
        proposal.status, proposal.decided_at = ConfigProposal.Status.APPLIED, now
        proposal.save(update_fields=["status", "decided_at"])
    return f"{site.name}: new config applied; it is crawled again on the next run."


def dismiss_proposal(proposal):
    proposal.status, proposal.decided_at = ConfigProposal.Status.DISMISSED, timezone.now()
    proposal.save(update_fields=["status", "decided_at"])
    return f"{proposal.site.name}: proposal dismissed; the site stays paused."
