"""In-app roster triage — the Prompt #18/#23 sweep discipline as a service.

For each new public-roster URL: fetch homepage (robots-respected, shared
throttled fetcher), detect platform, dry-run enumerate, then bucket into
approve / reject / needs-review. The gate logic, homepage www-fallback, adapter
build and persistence are REUSED from `add_site` (single source of truth) rather
than reimplemented; this module only adds the three-way bucketing + persistence
to RosterCandidate and the auto-approve/auto-reject side effects.

robots.txt + the >=5s throttle are unchanged — a single shared Fetcher spans a
whole sync, so its throttle spaces every request (incl. any Xintel candidates
sharing xintelapi.com.ar) exactly as the CLI sweeps did.
"""
import io
import re
import subprocess
import unicodedata
from dataclasses import dataclass, field

from django.utils import timezone

from ..fetch.fetcher import RobotsDisallowed, build_fetcher
from ..models import Platform, RosterCandidate, Site
from ..platforms.detector import detect_platform
from ..platforms.presets import preset_for
from .agency_list import db_site_urls, fetch_public_list, normalize_url

# Neighbourhoods any current/likely SearchCriteria targets (Prompt #23 rule).
TARGET_NB = ("villa urquiza", "urquiza", "colegiales", "saavedra", "coghlan",
             "nunez", "belgrano")

ISSUE_NUMBER = 20                                  # running public triage/rejection log
CODE_REPO = "King-Zalogon/property-listing-watcher"  # where Issue #20 lives (overridable via settings)


def _make_cmd():
    """A throwaway add_site Command whose stdout/stderr are captured (silent)."""
    from ..management.commands.add_site import Command
    return Command(stdout=io.StringIO(), stderr=io.StringIO())


def _fold(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s or "")
                   if not unicodedata.combining(c)).lower()


@dataclass
class TriageOutcome:
    url: str
    name: str
    base_url: str
    bucket: str                       # approved | rejected | needs_review
    platform: str = ""
    reason: str = ""
    listing_count: object = None
    complete: object = None
    sample_neighborhoods: list = field(default_factory=list)
    spec: object = None               # preset spec (for persistence on approve)
    site_config_override: object = None


def triage_url(url, fetcher, cmd=None):
    """Classify one candidate URL. Never raises — failures become 'rejected'."""
    cmd = cmd or _make_cmd()
    host = re.sub(r"^https?://(www\.)?", "", url).split("/")[0]
    site = Site(name=host, base_url=url, platform=Platform.OTHER)

    def out(bucket, **kw):
        return TriageOutcome(url=url, name=host, base_url=site.base_url, bucket=bucket, **kw)

    try:
        resp, base_url, client = cmd._get_homepage(fetcher, site, url)
    except RobotsDisallowed:
        return out("rejected", reason="robots.txt disallows automated access (apex and www)")
    except Exception as exc:
        return out("rejected", reason=f"fetch error / unreachable — {type(exc).__name__}: {exc}"[:200])

    if resp.status_code != 200:
        return out("rejected", reason=f"HTTP {resp.status_code} — site blocks automated access")

    html = resp.text or ""
    platform = detect_platform(html)
    site.platform = platform
    spec = preset_for(platform)
    adapter, override = cmd._build_adapter(site, client, platform, spec, html)

    if adapter is None and platform not in (Platform.PIXEL, Platform.XINTEL):
        synthesized = _try_synthesize(site, client, html, out)
        if synthesized is not None:
            return synthesized

    if adapter is None:
        if platform in (Platform.PIXEL, Platform.XINTEL):
            return out("needs_review", platform=platform,
                       reason=f"{platform} detected but config (id/keys) not extractable from homepage")
        if "application/ld+json" in html:
            extra = " + wp-json" if "/wp-json/" in html else ""
            return out("needs_review", platform=platform,
                       reason=f"JSON-LD present{extra} — possible structured SiteConfig path")
        return out("rejected", platform=platform,
                   reason=f"platform '{platform}' — no adapter/preset available")

    try:
        result = adapter.crawl()
    except Exception as exc:
        return out("rejected", platform=platform, reason=f"crawl error — {type(exc).__name__}: {exc}"[:200])

    nbs = sorted({pl.neighborhood for pl in result.listings if pl.neighborhood})[:12]
    if result.anomaly:
        return out("needs_review", platform=platform,
                   reason=f"parse anomaly: {result.note[:100]} (possible 2nd theme / JS — Issue #22 class)")
    enum = len(result.listings)
    if enum == 0:
        if "404" in (result.note or ""):
            return out("needs_review", platform=platform,
                       reason=f"{platform} confirmed but default catalog path 404s ({result.note[:60]})")
        return out("rejected", platform=platform,
                   reason=f"near-zero listings (enumerated 0, complete={result.complete})")

    failures = cmd._gate_failures(platform, result)
    if failures:
        return out("needs_review", platform=platform, listing_count=enum, complete=result.complete,
                   sample_neighborhoods=nbs, spec=spec, site_config_override=override,
                   reason="supported + enumerates but an auto-approve gate failed: " + "; ".join(failures))

    targets = sorted({nb for nb in nbs if any(t in _fold(nb) for t in TARGET_NB)})
    return out("approved", platform=platform, listing_count=enum, complete=result.complete,
               sample_neighborhoods=nbs, spec=spec, site_config_override=override,
               reason=f"{enum} listings, complete; target neighbourhoods in sample: {targets or 'none (gates-only)'}")


def _try_synthesize(site, client, html, out):
    """Unknown platform: generate a scraper config (onboarding/synth.py), then
    verify it with a real dry-run crawl. A usable result is proposed as
    needs_review with the spec attached, so approving the candidate onboards
    it; unknown platforms are never auto-enabled. None when nothing usable."""
    from ..onboarding.synth import synthesize_site
    from ..platforms.generic import GenericConfigAdapter

    try:
        spec, score, page_url = synthesize_site(client, site.base_url, html)
        if spec is None:
            return None
        result = GenericConfigAdapter(site, client, spec=spec).crawl()
    except Exception:
        return None
    n = len(result.listings)
    if result.anomaly or n < 3:
        return None
    nbs = sorted({pl.neighborhood for pl in result.listings if pl.neighborhood})[:12]
    return out("needs_review", platform=site.platform, listing_count=n, complete=result.complete,
               sample_neighborhoods=nbs, spec=spec,
               reason=(f"auto-generated scraper config from {page_url}: {n} listings parsed "
                       f"(prices {score.price:.0%}, m² {score.m2:.0%}, type {score.kind:.0%}); "
                       f"unknown platform, so it waits for your approval"))


def _persist_candidate(o):
    """Upsert a RosterCandidate row from a TriageOutcome."""
    cand, _ = RosterCandidate.objects.update_or_create(
        url=o.url,
        defaults={
            "platform": o.platform or "",
            "status": o.bucket,
            "reason": o.reason,
            "listing_count": o.listing_count,
            "complete": o.complete,
            "sample_neighborhoods": o.sample_neighborhoods,
        },
    )
    return cand


def _onboard(o, cmd):
    """Persist an approved candidate as an enabled Site (reuses add_site._persist)."""
    site = Site(name=o.name, base_url=o.base_url, platform=o.platform)
    cmd._persist(site, o.spec, o.site_config_override, enabled=True)
    return site


def sync_roster(limit=None, urls=None, stdout=None):
    """Fetch roster, triage new candidates, persist results + side effects.

    `urls` (normalized) overrides the roster-diff source (used to (re)triage a
    specific set, e.g. backfilling known needs-review URLs). Returns a summary
    dict. Auto-rejections are appended to the public log (Issue #20).
    """
    def emit(s):
        if stdout:
            stdout.write(s)

    if urls:
        targets = sorted({normalize_url(u) for u in urls if normalize_url(u)})
    else:
        roster = fetch_public_list()
        known_sites = db_site_urls()
        known_cands = set(RosterCandidate.objects.values_list("url", flat=True))
        targets = sorted(roster - known_sites - known_cands)
    total_new = len(targets)
    if limit is not None:
        targets = targets[:limit]

    cmd = _make_cmd()
    fetcher = build_fetcher()
    approved, rejected, review = [], [], []
    try:
        for url in targets:
            o = triage_url(url, fetcher, cmd)
            if o.bucket == "approved":
                site = _onboard(o, cmd)
                cand = _persist_candidate(o)
                cand.site = site
                cand.save(update_fields=["site"])
                approved.append(cand)
                emit(f"APPROVED {url} ({o.platform}, {o.listing_count} listings) -> enabled Site")
            elif o.bucket == "rejected":
                rejected.append(_persist_candidate(o))
                emit(f"REJECTED {url} — {o.reason}")
            else:
                review.append(_persist_candidate(o))
                emit(f"REVIEW   {url} — {o.reason}")
    finally:
        fetcher.close()

    logged = log_rejections_to_github(rejected)
    summary = {
        "processed": len(targets), "total_new": total_new,
        "approved": len(approved), "rejected": len(rejected),
        "needs_review": len(review), "github_logged": logged,
    }
    emit(f"SUMMARY processed={summary['processed']} total_new={summary['total_new']} "
         f"approved={summary['approved']} rejected={summary['rejected']} "
         f"needs_review={summary['needs_review']} github_logged={summary['github_logged']}")
    return summary


def approve_candidate(candidate, cmd=None):
    """Human approval of a needs-review candidate: fresh dry-run, then persist
    enabled if it still parses. Re-confirming with a fresh crawl (rather than
    trusting possibly-stale stored data) is the safer choice and reuses the
    exact onboarding path. Returns (ok, message)."""
    cmd = cmd or _make_cmd()
    if Site.objects.filter(base_url__in=_host_variants(candidate.url)).exists():
        candidate.status = RosterCandidate.Status.APPROVED
        candidate.decided_at = timezone.now()
        candidate.save(update_fields=["status", "decided_at"])
        return False, "A Site with this URL already exists; marked approved."
    fetcher = build_fetcher()
    try:
        o = triage_url(candidate.url, fetcher, cmd)
    finally:
        fetcher.close()
    # listing_count is set only when an adapter built AND crawled >=1 listing
    # (the approved or gate-failed-review buckets). Anything else (anomaly, 404,
    # unreachable, no-adapter) cannot be onboarded — keep it and say why.
    if not o.listing_count:
        return False, f"Not onboardable on re-check: {o.reason}"
    site = _onboard(o, cmd)
    candidate.site = site
    candidate.platform = o.platform or candidate.platform
    candidate.listing_count = o.listing_count
    candidate.complete = o.complete
    candidate.sample_neighborhoods = o.sample_neighborhoods or candidate.sample_neighborhoods
    candidate.status = RosterCandidate.Status.APPROVED
    candidate.reason = f"Approved in-app: {o.reason}"
    candidate.decided_at = timezone.now()
    candidate.save()
    return True, f"Onboarded {site.name} ({o.platform}, {o.listing_count} listings) — enabled."


def reject_candidate(candidate, reason=""):
    """Human rejection of a candidate; records reason + logs to Issue #20."""
    candidate.status = RosterCandidate.Status.REJECTED
    if reason:
        candidate.reason = reason
    candidate.decided_at = timezone.now()
    candidate.save()
    log_rejections_to_github([candidate])
    return True, f"Rejected {candidate.url}."


def _host_variants(url):
    if "://www." in url:
        other = url.replace("://www.", "://", 1)
    else:
        other = url.replace("://", "://www.", 1)
    return [url, url + "/", other, other + "/"]


def log_rejections_to_github(candidates, issue=ISSUE_NUMBER, repo=None):
    """Append a rejection comment to Issue #20 via `gh` (same mechanism as the
    CLI sweeps used). Best-effort: never raises, never blocks the caller on a
    GitHub failure. Marks logged_to_github on success. Returns count logged."""
    from django.conf import settings
    repo = repo or getattr(settings, "WATCHER_REPO", CODE_REPO)
    pending = [c for c in candidates if not c.logged_to_github]
    if not pending:
        return 0
    lines = [f"- {c.url} — {c.reason}" for c in pending]
    body = ("## In-app sync rejections (Prompt #24 mechanism)\n\n"
            "Rejected via the in-app roster sync / needs-review actions:\n\n" + "\n".join(lines))
    try:
        subprocess.run(
            ["gh", "issue", "comment", str(issue), "-R", repo, "--body", body],
            check=True, capture_output=True, text=True, timeout=60,
        )
    except Exception:
        return 0  # best-effort — a GitHub outage must not break sync or the UI
    for c in pending:
        c.logged_to_github = True
        c.save(update_fields=["logged_to_github"])
    return len(pending)
