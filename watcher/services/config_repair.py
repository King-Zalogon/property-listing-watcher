"""Propose a replacement scraper config for a site paused by a parse anomaly, or gone stale.

A layout change pauses a site (ingest, kickstart §6), and a catalog that moved just stops producing
listings (the STALE alert). run_watch then asks the
config synthesizer (onboarding/synth.py) for a new config from the live pages,
using the run's shared Fetcher (robots.txt + the >=5s gap still apply), and
verifies it with a dry-run crawl. A proposal must pass normalized validation and ordinarily find
most of the listings already stored for the site, so applying it can't turn
the whole catalog into "new" listings and delist the old ones.

A proposal that passes the objective gates (complete crawl, services/site_quality ok, finds >= 80%
of the stored listings) is applied automatically and the site resumes on probation (Issue #131);
any other waits for the user, who applies or dismisses it from the Matches page banner.
"""
from contextlib import nullcontext
from datetime import timedelta
from urllib.parse import urljoin, urlsplit

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from ..fetch.fetcher import SiteClient
from ..job_limits import JOB_INTERVAL
from ..models import ConfigProposal, ListingStatus, Platform, SiteConfig, SiteDrift, SiteHealth
from ..onboarding.synth import synthesize_site
from ..platforms.generic import GenericConfigAdapter
from ..platforms.site_specs import patched_spec, spec_for_host
from ..platforms.tokko import TokkoAdapter
from . import site_quality
from .health_alerts import is_stale
from .run_quality import assess as assess_run_quality
from .site_config import store_site_config
from .site_trends import degraded_sites

# A paused site whose repair found nothing is looked at again after this long.
RETRY_AFTER = JOB_INTERVAL
# A dismissed proposal isn't offered again for this long.
QUIET_AFTER_DISMISS = timedelta(days=14)
# Share of the site's stored active listings a proposal must find again.
MIN_FOUND_AGAIN = 0.5
# A proposal is applied without a click only when it also finds at least this share of the listings
# already stored (so ids don't change and nothing is mass-delisted) and passes the quality gates.
AUTO_APPLY_FOUND_AGAIN = 0.8
# Platform adapters a generated config replaces (the site becomes config-driven).
_CODE_ADAPTERS = {Platform.TOKKO, Platform.PIXEL, Platform.XINTEL}
# A proactive replacement must recover at least this share of what each degraded metric lost (Issue #250).
MIN_RECOVERY = 0.8
# Degradation metric -> the key of the proposal's own quality metrics.
_QUALITY_KEY = {"listings": "valid_count", "price": "price_coverage", "area": "area_coverage",
                "location": "location_coverage", "type": "type_coverage"}


def needs_repair(site, now=None):
    """Paused by a parse anomaly, or enabled but stale (no success within STALE_HOURS: a catalog that
    404s or moved never raises an anomaly, it just stops producing listings)."""
    now = now or timezone.now()
    health = SiteHealth.objects.filter(site=site).first()
    if health and health.paused and "RobotsDisallowed" in (health.note or ""):
        return False   # the site's robots.txt forbids reading it: no replacement config can change that
    broken = bool(health) and (health.paused or is_stale(health, now, settings.WATCHER["STALE_HOURS"]))
    if not (site.enabled and broken):
        return False
    return _not_recently_handled(site, health, now)


def _not_recently_handled(site, health, now):
    """No proposal waiting, none dismissed lately, and the last look was a while ago."""
    if site.config_proposals.filter(status=ConfigProposal.Status.PENDING).exists():
        return False
    if site.config_proposals.filter(status=ConfigProposal.Status.DISMISSED,
                                    decided_at__gt=now - QUIET_AFTER_DISMISS).exists():
        return False
    return health.repair_checked_at is None or health.repair_checked_at <= now - RETRY_AFTER


def proactive_repair_due(site, now=None):
    """A site that still runs but whose page structure changed (SiteDrift flagged) AND that is measurably
    degraded against its own history (services/site_trends): look for a better config before it breaks."""
    now = now or timezone.now()
    health = SiteHealth.objects.filter(site=site).first()
    if not (site.enabled and health and not health.paused):
        return False
    if not SiteDrift.objects.filter(site=site, flagged=True).exists():
        return False
    if not degraded_sites([site]).get(site.id):
        return False
    return _not_recently_handled(site, health, now)


def beats_current(site, result):
    """(ok, why): does a proposal's crawl recover what the site's degraded metrics lost? Each degraded metric must
    get back at least ``MIN_RECOVERY`` of the gap between its latest run and its usual level."""
    issues = degraded_sites([site]).get(site.id, [])
    if not issues:
        return False, "the site is not degraded any more"
    metrics = assess_run_quality([pl for pl in result.listings], complete=result.complete).metrics
    for d in issues:
        new = metrics.get(_QUALITY_KEY[d.metric])
        if new is None:
            return False, f"the proposal does not measure {d.label}"
        gap = d.usual - d.value
        if gap > 0 and (float(new) - d.value) < MIN_RECOVERY * gap:
            return False, (f"{d.label}: the proposal gets {float(new):.2f}, the site was at {d.value:.2f} "
                           f"and usually {d.usual:.2f}; it does not recover enough")
    return True, ""


def _reviewed_spec(site):
    """The hand-reviewed spec registered for this site's host (platforms/site_specs), or its stored
    spec with the reviewed patch for the host merged in (``SPEC_PATCHES``, Issue #297), unless the
    site already runs exactly that (then it is not a repair)."""
    host = urlsplit(site.base_url or "").hostname
    config = SiteConfig.objects.filter(site=site).first()
    spec = spec_for_host(host)
    if spec is None and config is not None and config.spec:
        spec = patched_spec(host, config.spec)
    if spec is None:
        return None
    return None if site.platform not in _CODE_ADAPTERS and config is not None and config.spec == spec else spec


def _catalog_seeds(site, client):
    """Sale pages can disappear from navigation even while the catalog still works."""
    base = urlsplit(site.base_url)
    if (base.hostname or "").removeprefix("www.") == "dlaurenzano.com":
        return [urljoin(site.base_url, "/propiedades/todas/venta")]
    if not SiteHealth.objects.filter(site=site, paused=True, note__contains="no cards parsed").exists():
        return []
    if site.platform == Platform.TOKKO:
        paths = [TokkoAdapter(site, client).category_path]
    else:
        stored = SiteConfig.objects.filter(site=site).values_list("spec", flat=True).first() or {}
        paths = stored.get("enumeration", {}).get("index_urls", [])[:2]
    urls = (urljoin(site.base_url, path) for path in paths if isinstance(path, str))
    return [url for url in urls if urlsplit(url)[:2] == base[:2] and url.rstrip("/") != site.base_url.rstrip("/")]


def propose_repair(site, fetcher, proactive=False):
    """Look for a working config; returns (ConfigProposal | None, message). ``proactive``: the site still runs
    (structure drift + degradation), so a replacement is kept only if it beats the current parse on evidence."""
    remaining = getattr(fetcher, "site_seconds_left", {}).get(site.pk, settings.WATCHER["SITE_CRAWL_BUDGET_SECONDS"])
    if remaining <= 0:
        return None, "no remaining site budget for repair"
    budget = getattr(fetcher, "optional_budget", None)
    with budget(min(remaining, 180), 24) if budget else nullcontext():
        return _propose(site, fetcher, proactive)


def _propose(site, fetcher, proactive):
    SiteHealth.objects.filter(site=site).update(repair_checked_at=timezone.now())
    client = SiteClient(fetcher, site)
    reviewed = _reviewed_spec(site)
    if reviewed is not None:
        spec, page_url = reviewed, ""
    else:
        resp = client.get(site.base_url)
        seeds = _catalog_seeds(site, client)
        if resp.status_code != 200 and not (seeds and resp.status_code in (404, 410)):
            return None, f"homepage returned HTTP {resp.status_code}"
        spec, _score, page_url = synthesize_site(
            client, site.base_url, resp.text if resp.status_code == 200 else "", seeds=seeds)
        if spec is None:
            return None, "no listing cards recognisable on the homepage or its catalog pages"
    result = GenericConfigAdapter(site, client, spec=spec).crawl()
    if result.anomaly or not result.listings:
        return None, f"generated config did not survive a crawl ({result.note or 'no listings'})"
    # A pending proposal suppresses all later discovery. Never queue a config ingest would reject.
    normalized = assess_run_quality(result.listings, complete=result.complete)
    if normalized.verdict == "failed":
        return None, "generated config rejected: " + "; ".join(normalized.failures)
    accepted = normalized.accepted
    known = set(site.listings.filter(status__in=[ListingStatus.ACTIVE, ListingStatus.RESERVED])
                .values_list("publication_id", flat=True))
    found = {pl.publication_id for pl in accepted}
    again = len(known & found)
    if known and again < MIN_FOUND_AGAIN * len(known) and reviewed is None:
        return None, (f"generated config finds only {again} of the {len(known)} listings already "
                      "stored (listing IDs would change); not proposed")
    if proactive:
        better, why = beats_current(site, result)
        if not better:
            return None, f"proactive repair: not proposed ({why})"
    proposal = ConfigProposal.objects.create(
        site=site, spec=spec, listings=len(accepted),
        with_price=sum(1 for pl in accepted if pl.native_price is not None),
        known=len(known), found_again=again, complete=result.complete, page_url=page_url or "")
    # Not stored: what the objective gates said about the crawl behind this proposal, and whether the
    # spec is the hand-reviewed one registered for this host (its ids may differ from the stored ones).
    proposal.reviewed = reviewed is not None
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
    if getattr(proposal, "reviewed", False):
        return True   # a person reviewed this spec for this host (e.g. the site changed platform: new ids)
    return proposal.known == 0 or proposal.found_again >= AUTO_APPLY_FOUND_AGAIN * proposal.known


def apply_proposal(proposal):
    """Install the proposed config and resume the site."""
    site, now = proposal.site, timezone.now()
    with transaction.atomic():
        cfg = SiteConfig.objects.filter(site=site).first() or SiteConfig(site=site)
        previous = f"{site.platform} adapter" if site.platform in _CODE_ADAPTERS and not cfg.pk \
            else f"{cfg.selector_origin} config"
        notes = (cfg.notes + "\n" if cfg.notes else "") + \
            f"{now:%Y-%m-%d}: replaced the {previous} after a parse anomaly (generated config)."
        store_site_config(site, proposal.spec, SiteConfig.Origin.INDUCED, notes=notes)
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
