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

Time-boxed runs (Issue #47): the in-app button passes a `budget_seconds`, and
each candidate is also capped (`CANDIDATE_BUDGET_SECONDS`) by `_BudgetFetcher`,
which refuses further requests past the deadline. A candidate that hits its own
cap goes to needs-review; one cut by the run's budget is left for the next
click, where it runs first with a full cap. Each new candidate is also saved as
an "unfinished" needs-review row before triage starts, so even a hard-killed
run never makes the next click redo the same candidate.
"""
import io
import re
import subprocess
import time
import unicodedata
from dataclasses import dataclass, field
from urllib.parse import urljoin

from django.utils import timezone

from ..fetch.fetcher import RobotsDisallowed, build_fetcher
from ..models import Platform, RosterCandidate, Site, SiteConfig
from ..platforms.detector import detect_platform
from ..platforms.registry import platform_for_spec, resolve_onboarding_spec
from .agency_list import db_site_urls, fetch_public_list, normalize_url
from .roster_queue import review_entries
from .run_quality import assess

# Neighbourhoods any current/likely SearchCriteria targets (Prompt #23 rule).
TARGET_NB = ("villa urquiza", "urquiza", "colegiales", "saavedra", "coghlan",
             "nunez", "belgrano")

# Time-boxed (in-app) sync, Issue #47. A healthy Tokko candidate is robots +
# homepage + ~10 catalog pages at >=5s each (~60s); a dead host used to cost
# ~105s per request (30s timeout x 3 attempts + back-off), 4 requests with the
# www fallback. Budgeted runs use shorter requests so one in-flight request
# overruns a deadline by at most ~40s (15s x 2 attempts + 5s back-off + 5s throttle).
CANDIDATE_BUDGET_SECONDS = 90
MIN_START_SECONDS = 20      # don't start a candidate with less budget left than this
BUDGETED_REQUEST_TIMEOUT = 15.0
BUDGETED_MAX_RETRIES = 2
APPROVE_BUDGET_SECONDS = 240   # in-app Approve re-check (Issue #50): longer than a sync cap, still bounded
UNFINISHED_REASON = ("Triage started but did not finish (the sync was stopped). "
                     "Approve re-checks it; Reject drops it.")

_clock = time.monotonic     # patched in tests

ISSUE_NUMBER = 20                                  # running public triage/rejection log
CODE_REPO = "King-Zalogon/property-listing-watcher"  # where Issue #20 lives (overridable via settings)


class TriageBudgetExceeded(Exception):
    """A time-boxed triage ran out of time; no further requests are made."""


class _BudgetFetcher:
    """Wraps the run's single shared Fetcher and refuses requests past a deadline.

    Every request still goes through the wrapped Fetcher (same throttle, same
    User-Agent; SiteClient still checks robots.txt), so politeness is
    unchanged. Adapters and load_robots swallow some exceptions, so the caller
    checks `tripped` afterwards instead of trusting the outcome. Once tripped,
    every later get() raises before touching the network.
    """

    def __init__(self, fetcher):
        self._fetcher = fetcher
        self.deadline = None
        self.tripped = False

    def start(self, deadline):
        self.deadline, self.tripped = deadline, False

    def get(self, url, headers=None, check_robots=True, redirect_guard=None):
        if self.deadline is not None and _clock() >= self.deadline:
            self.tripped = True
            raise TriageBudgetExceeded(url)
        return self._fetcher.get(
            url, headers=headers, check_robots=check_robots, redirect_guard=redirect_guard
        )

    def __getattr__(self, name):  # user_agent, delay, close, ...
        return getattr(self._fetcher, name)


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
    neighborhoods: list = field(default_factory=list)   # every barrio, not only the sample (Issue #423)
    spec: object = None               # selected spec (for persistence on approve)
    spec_origin: object = None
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
    detected_platform = detect_platform(html)
    spec, spec_origin = resolve_onboarding_spec(site, detected_platform)
    platform = platform_for_spec(detected_platform, spec_origin)
    site.platform = platform
    adapter, override = cmd._build_adapter(site, client, platform, spec, html)

    if adapter is None and platform not in (Platform.PIXEL, Platform.XINTEL):
        synthesized = _try_synthesize(site, client, html, out, cmd)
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

    if platform == Platform.TOKKO and not result.listings and spec is None:
        missing = result.note in ("page 1 returned HTTP 404", "page 1 returned HTTP 410")
        changed = result.anomaly and "no cards parsed" in (result.note or "")
        if missing or changed:
            # Only retry the default route if it actually returned a page.
            seeds = [urljoin(site.base_url, adapter.category_path)] if changed else []
            fallback = _try_synthesize(site, client, html, out, cmd, sales_only=True, seeds=seeds)
            if fallback is not None:
                return fallback

    barrios = sorted({pl.neighborhood for pl in result.listings if pl.neighborhood})
    nbs = barrios[:12]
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

    failures = cmd._gate_failures(platform, result, site.base_url)
    if failures:
        return out("needs_review", platform=platform, listing_count=enum, complete=result.complete,
                   sample_neighborhoods=nbs, spec=spec, spec_origin=spec_origin,
                   site_config_override=override,
                   reason="supported + enumerates but an auto-approve gate failed: " + "; ".join(failures))

    targets = sorted({nb for nb in nbs if any(t in _fold(nb) for t in TARGET_NB)})
    return out("approved", platform=platform, listing_count=enum, complete=result.complete,
               sample_neighborhoods=nbs, neighborhoods=barrios, spec=spec, spec_origin=spec_origin,
               site_config_override=override,
               reason=f"{enum} listings, complete; target neighbourhoods in sample: {targets or 'none (gates-only)'}")


def _try_synthesize(site, client, html, out, cmd=None, *, sales_only=False, seeds=()):
    """Unknown or changed platform: generate a scraper config (onboarding/synth.py), then
    verify it with a real dry-run crawl and the same objective quality gates as any
    other site (services/site_quality). A spec that passes is approved (and enabled on
    probation); one that does not is proposed as needs_review with the reasons, so the
    candidate can still be approved by hand. None when nothing usable (Issue #108)."""
    from ..onboarding.synth import synthesize_site
    from ..platforms.generic import GenericConfigAdapter

    try:
        spec, score, page_url = synthesize_site(client, site.base_url, html, sales_only=sales_only, seeds=seeds)
        if spec is None:
            return None
        result = GenericConfigAdapter(site, client, spec=spec).crawl()
    except Exception:
        return None
    n = len(result.listings)
    if result.anomaly or n < 3:
        return None
    barrios = sorted({pl.neighborhood for pl in result.listings if pl.neighborhood})
    nbs = barrios[:12]
    summary = (f"auto-generated scraper config from {page_url}: {n} listings parsed "
               f"(prices {score.price:.0%}, m² {score.m2:.0%}, type {score.kind:.0%})")
    # Tokko dispatch takes precedence over stored configs. Persist a working generic adapter instead.
    platform = Platform.OTHER if sales_only else site.platform
    failures = (cmd or _make_cmd())._gate_failures(platform, result, site.base_url)
    quality = assess(result.listings, complete=result.complete)
    if quality.verdict == "failed":
        failures.extend(quality.failures)
    if failures:
        return out("needs_review", platform=platform, listing_count=n, complete=result.complete,
                   sample_neighborhoods=nbs, spec=spec, spec_origin=SiteConfig.Origin.INDUCED,
                   reason=f"{summary}; not enabled, quality gates failed: " + "; ".join(failures))
    return out("approved", platform=platform, listing_count=n, complete=result.complete,
               sample_neighborhoods=nbs, neighborhoods=barrios, spec=spec, spec_origin=SiteConfig.Origin.INDUCED,
               reason=f"{summary}; passed the quality gates, enabled on probation")


def _persist_candidate(o, count=True):
    """Upsert a RosterCandidate row from a TriageOutcome. ``count=False`` when the caller already
    counted this check (the sweep does it before the first request)."""
    from .roster_sweep import engine_revision

    cand, _ = RosterCandidate.objects.update_or_create(
        url=o.url,
        defaults={
            "platform": o.platform or "",
            "status": o.bucket,
            "reason": o.reason,
            "listing_count": o.listing_count,
            "complete": o.complete,
            "sample_neighborhoods": o.sample_neighborhoods,
            "checked_at": timezone.now(),
            "engine": engine_revision(),
        },
    )
    if count:
        cand.checks += 1
        cand.save(update_fields=["checks"])
    return cand


def _onboard(o, cmd):
    """Persist an approved candidate as an enabled Site (reuses add_site._persist)."""
    site = Site(name=o.name, base_url=o.base_url, platform=o.platform)
    cmd._persist(site, o.spec, o.site_config_override, enabled=True, origin=o.spec_origin)
    return site


def sync_roster(limit=None, urls=None, stdout=None, budget_seconds=None):
    """Fetch roster, triage new candidates, persist results + side effects.

    `urls` (normalized) overrides the roster-diff source (used to (re)triage a
    specific set, e.g. backfilling known needs-review URLs). `budget_seconds`
    time-boxes the run (see the module docstring); None means no limit (CLI).
    Returns a summary dict. Auto-rejections are appended to the public log
    (Issue #20), including on a run stopped by its budget.
    """
    def emit(s):
        if stdout:
            stdout.write(s)

    run_deadline = _clock() + budget_seconds if budget_seconds else None
    if urls:
        targets = sorted({normalize_url(u) for u in urls if normalize_url(u)})
    else:
        roster = fetch_public_list()
        known_sites = db_site_urls()
        known_cands = set(RosterCandidate.objects.values_list("url", flat=True))
        targets = sorted(roster - known_sites - known_cands)
    reserved = review_entries()
    targets = [u for u in targets if normalize_url(u) not in reserved]
    total_new = len(targets)
    if limit is not None:
        targets = targets[:limit]

    cmd = _make_cmd()
    if run_deadline is None:
        fetcher = build_fetcher()
    else:
        fetcher = _BudgetFetcher(build_fetcher(timeout=BUDGETED_REQUEST_TIMEOUT,
                                               max_retries=BUDGETED_MAX_RETRIES))
    approved, rejected, review = [], [], []
    stopped_early = False
    try:
        for url in targets:
            if run_deadline is not None:
                left = run_deadline - _clock()
                if left < MIN_START_SECONDS:
                    stopped_early = True
                    break
                own_deadline = _clock() + CANDIDATE_BUDGET_SECONDS
                fetcher.start(min(own_deadline, run_deadline))
            # Saved before triage so a killed run can't make the next click
            # redo this candidate forever (Issue #47). Existing rows (--url
            # re-triage) keep their data until the new outcome replaces it.
            _, placeholder = RosterCandidate.objects.get_or_create(
                url=url, defaults={"status": RosterCandidate.Status.NEEDS_REVIEW,
                                   "reason": UNFINISHED_REASON})
            o = triage_url(url, fetcher, cmd)
            if run_deadline is not None and fetcher.tripped:
                if own_deadline > run_deadline and (approved or rejected or review):
                    # Cut by the run's budget, not its own cap: retry it first
                    # (with a full cap) on the next click. The run's first
                    # candidate is never deferred, so every click makes progress.
                    if placeholder:
                        RosterCandidate.objects.filter(url=url).delete()
                    stopped_early = True
                    emit(f"DEFERRED {url} — run budget of {budget_seconds}s reached")
                    break
                o = TriageOutcome(
                    url=url, name=o.name, base_url=o.base_url, bucket="needs_review",
                    platform=o.platform,
                    reason=(f"triage stopped at the {CANDIDATE_BUDGET_SECONDS}s per-site time limit "
                            f"(slow, unreachable or very large site). Approve re-checks it "
                            f"with a longer limit; Reject drops it."))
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
    processed = len(approved) + len(rejected) + len(review)
    summary = {
        "processed": processed, "total_new": total_new,
        "approved": len(approved), "rejected": len(rejected),
        "needs_review": len(review), "github_logged": logged,
        "stopped_early": stopped_early,
    }
    emit(f"SUMMARY processed={summary['processed']} total_new={summary['total_new']} "
         f"approved={summary['approved']} rejected={summary['rejected']} "
         f"needs_review={summary['needs_review']} github_logged={summary['github_logged']} "
         f"stopped_early={int(stopped_early)}")
    return summary


def approve_candidate(candidate, cmd=None, budget_seconds=None):
    """Human approval of a needs-review candidate: fresh dry-run, then persist
    enabled if it still parses. Re-confirming with a fresh crawl (rather than
    trusting possibly-stale stored data) is the safer choice and reuses the
    exact onboarding path. Returns (ok, message).

    `budget_seconds` (Issue #50; the in-app button passes one) time-boxes the
    re-check like a sync does. If it runs out the candidate is left untouched
    in needs-review: a half-crawled result is never onboarded."""
    if normalize_url(candidate.url) in review_entries():
        return False, "Review-only candidate. Check the catalog and confirm a compatible schedule before enabling."
    cmd = cmd or _make_cmd()
    if Site.objects.filter(base_url__in=_host_variants(candidate.url)).exists():
        candidate.status = RosterCandidate.Status.APPROVED
        candidate.decided_at = timezone.now()
        candidate.save(update_fields=["status", "decided_at"])
        return False, "A Site with this URL already exists; marked approved."
    if budget_seconds:
        fetcher = _BudgetFetcher(build_fetcher(timeout=BUDGETED_REQUEST_TIMEOUT,
                                               max_retries=BUDGETED_MAX_RETRIES))
        fetcher.start(_clock() + budget_seconds)
    else:
        fetcher = build_fetcher()
    try:
        o = triage_url(candidate.url, fetcher, cmd)
        tripped = getattr(fetcher, "tripped", False)
    finally:
        fetcher.close()
    if tripped:
        return False, (f"Re-check took longer than {budget_seconds}s and was stopped; "
                       f"the candidate is unchanged. Click Approve again to retry.")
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
