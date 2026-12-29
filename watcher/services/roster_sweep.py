"""The unattended roster sweep (Issue #423): ``cycle`` finds new sites and re-checks its own old verdicts.

Triage used to run only from the "Check for new agencies" button, and a URL that had been looked at once
was never looked at again, although the parsing code kept learning and DNS errors go away. A sweep takes a
few roster URLs per cycle, in this order: never checked, started but not finished, stale verdicts (oldest
check first). Each one goes through ``roster_triage.triage_url`` and the same quality gates as ever.

Left alone for good: a person's decision (``decided_at``), any URL that is already a Site (a disabled or
taken-down site keeps its row), and a site that refused us (robots.txt, 401, 403...).

An unattended sweep is stricter than a click: every site it enables is crawled on every run, so a site that
passes the gates but lists nothing in the barrios of the enabled searches is parked, not enabled. A re-check
can only improve a verdict; a worse answer (a DNS blip) just moves the next check further away.
"""
import hashlib
import re
from dataclasses import dataclass, field
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from .. import logs
from ..geo.barrios import same_barrio
from ..models import RosterCandidate, SearchCriteria
from . import roster_triage
from .agency_list import db_site_urls, fetch_public_list, normalize_url
from .roster_queue import QUEUED_REASON, review_entries

# Longest check of one site: a big catalog (~200 s at >=5 s per page) plus the bounded detail pass (300 s).
SITE_SECONDS = 600
# Don't start a site with less than this left: it would be cut and done again in the next cycle.
MIN_START_SECONDS = 120

# Days before the second check; doubled after each further one.
UNFINISHED_DAYS = 1
TRANSIENT_DAYS = 7
PARSING_DAYS = 30
ENGINE_CHANGED_DAYS = 7     # a parsing verdict, when the parsing code is no longer the one that gave it
MAX_DAYS = 180

OFF_TARGET = "parked: passes the quality gates, but lists nothing in the barrios of your searches"
_MAX_BARRIOS = 80

_REFUSED = re.compile(r"robots\.txt disallows|RobotsDisallowed|BlockedTarget|HTTP (401|403|407|451)\b")
_TRANSIENT = re.compile(r"^fetch error|^HTTP \d{3}\b|^crawl error — \w*(Timeout|ConnectError|ReadError|ProtocolError)")
_TIME_LIMIT = re.compile(r"triage stopped at the (\d+)s per-site time limit")
_RANK = {RosterCandidate.Status.REJECTED: 0, RosterCandidate.Status.NEEDS_REVIEW: 1,
         RosterCandidate.Status.APPROVED: 2}


@lru_cache(maxsize=1)
def engine_revision():
    """A fingerprint of the code that decides whether a site can be parsed. Computed from the files, so
    nobody has to remember to bump a number when an adapter or the synthesizer improves."""
    root = Path(__file__).resolve().parent.parent
    files = [*sorted((root / "platforms").glob("*.py")), root / "onboarding" / "synth.py",
             root / "normalize.py", root / "services" / "site_quality.py",
             root / "services" / "roster_triage.py", root / "services" / "run_quality.py"]
    sha = hashlib.sha256()
    for path in files:
        sha.update(path.name.encode() + b"\0" + path.read_bytes().replace(b"\r\n", b"\n"))
    return sha.hexdigest()[:12]


def verdict_kind(reason):
    """'refused' | 'unfinished' | 'off_target' | 'transient' | 'parsing', from a candidate's stored reason
    (rows written before this module have nothing else to go by)."""
    reason = reason or ""
    if reason in (roster_triage.UNFINISHED_REASON, QUEUED_REASON):
        return "unfinished"
    if _REFUSED.search(reason):
        return "refused"
    limit = _TIME_LIMIT.search(reason)
    if limit:       # the button's short cap says nothing about the site; running out of ours does
        return "unfinished" if int(limit.group(1)) < SITE_SECONDS else "parsing"
    if reason.startswith(OFF_TARGET):
        return "off_target"
    return "transient" if _TRANSIENT.search(reason) else "parsing"


def target_barrios():
    """The barrios of the enabled searches; [] when any barrio is fine (or there is no search)."""
    wanted = []
    for names in SearchCriteria.objects.filter(enabled=True).values_list("neighborhoods", flat=True):
        if not names:
            return []
        wanted.extend(names)
    return wanted


def _on_target(barrios, wanted):
    """No barrio published at all is not evidence of being elsewhere (ingest can infer it later)."""
    return not wanted or not barrios or any(same_barrio(b, w) for b in barrios for w in wanted)


def due_at(cand, wanted=()):
    """When a candidate should be checked again, or None for never."""
    if cand.decided_at or cand.status == RosterCandidate.Status.APPROVED:
        return None
    kind = verdict_kind(cand.reason)
    if kind == "refused":
        return None
    checked = cand.checked_at or cand.updated_at
    if kind == "unfinished" and not cand.checks:
        return checked
    if kind == "off_target" and _on_target(cand.sample_neighborhoods, wanted):
        return checked      # the searches changed and now cover it
    if kind == "unfinished":
        days = UNFINISHED_DAYS
    elif kind == "transient":
        days = TRANSIENT_DAYS
    elif kind == "parsing" and cand.engine != engine_revision():
        days = ENGINE_CHANGED_DAYS
    else:
        days = PARSING_DAYS
    return checked + timedelta(days=min(MAX_DAYS, days * 2 ** min(max(cand.checks - 1, 0), 10)))


def queue(roster, now=None):
    """[(url, why)] of everything due, in the order it should be checked."""
    now = now or timezone.now()
    wanted = target_barrios()
    sites = db_site_urls()
    reserved = review_entries()
    rows = {c.url: c for c in RosterCandidate.objects.all()}
    out = [(url, "new") for url in sorted(roster - sites - set(rows)) if normalize_url(url) not in reserved]
    due = []
    for url, cand in rows.items():
        if normalize_url(url) in sites or normalize_url(url) in reserved:
            continue
        when = due_at(cand, wanted)
        if when is not None and when <= now:
            kind = verdict_kind(cand.reason)
            due.append((kind != "unfinished", cand.checked_at or cand.updated_at, url, kind))
    return out + [(url, f"re-check: {kind}") for _, _, url, kind in sorted(due)]


@dataclass
class SweepReport:
    due: int = 0
    enabled: list = field(default_factory=list)
    review: list = field(default_factory=list)
    rejected: list = field(default_factory=list)
    unchanged: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    roster_error: str = ""

    @property
    def checked(self):
        return sum(map(len, (self.enabled, self.review, self.rejected, self.unchanged, self.errors)))

    def line(self):
        text = (f"{self.checked} of {self.due} due site(s) checked: {len(self.enabled)} enabled, "
                f"{len(self.review)} need review, {len(self.rejected)} rejected, "
                f"{len(self.unchanged)} unchanged")
        if self.enabled:
            text += f"; now watched: {', '.join(self.enabled)}"
        if self.errors:
            text += f"; {len(self.errors)} error(s): {'; '.join(self.errors)}"
        if self.roster_error:
            text += f"; public roster not read ({self.roster_error}), known candidates only"
        return text


def _settle(outcome, wanted):
    """Park an approval that would only add crawl time."""
    if outcome.bucket == "approved" and not _on_target(outcome.neighborhoods, wanted):
        outcome.bucket = "rejected"
        outcome.sample_neighborhoods = outcome.neighborhoods[:_MAX_BARRIOS]
        outcome.reason = (f"{OFF_TARGET} ({outcome.listing_count} listings). Checked again by itself; "
                          "enabled if your searches or its stock change.")
    return outcome


def _record(outcome, before, cmd, report):
    """Store one outcome. ``before`` is the (status, kind) the row had, or None for a new URL."""
    if before and before[1] != "unfinished" and _RANK[outcome.bucket] < _RANK[before[0]]:
        report.unchanged.append(outcome.url)
        return "unchanged"
    with transaction.atomic():      # an approved row always has its Site
        site = roster_triage._onboard(outcome, cmd) if outcome.bucket == "approved" else None
        cand = roster_triage._persist_candidate(outcome, count=False)
        if site:
            cand.site = site
            cand.save(update_fields=["site"])
    if site:
        report.enabled.append(outcome.url)
    elif outcome.bucket == "needs_review":
        report.review.append(outcome.url)
    else:
        report.rejected.append(outcome.url)
    return outcome.bucket


def read_roster():
    """(urls, error): an unreachable public list only means no new URLs this time."""
    try:
        return fetch_public_list(), ""
    except Exception as exc:
        return set(), type(exc).__name__


def _start(url, old):
    """Count the check before its first request, so a site that kills the run backs off like any other."""
    stamp = {"checked_at": timezone.now(), "engine": engine_revision()}
    if old is None:
        RosterCandidate.objects.create(url=url, status=RosterCandidate.Status.NEEDS_REVIEW,
                                       reason=roster_triage.UNFINISHED_REASON, checks=1, **stamp)
    else:
        RosterCandidate.objects.filter(pk=old.pk).update(checks=F("checks") + 1, **stamp)


def _undo_start(url, old):
    if old is None:
        RosterCandidate.objects.filter(url=url).delete()
    else:
        RosterCandidate.objects.filter(pk=old.pk).update(
            checks=old.checks, checked_at=old.checked_at, engine=old.engine)


def sweep(limit=None, budget_seconds=None):
    """Check up to ``limit`` due URLs within ``budget_seconds``. The caller holds the crawl lock."""
    limit = settings.WATCHER["ROSTER_SWEEP_PER_CYCLE"] if limit is None else limit
    budget_seconds = settings.WATCHER["ROSTER_SWEEP_SECONDS"] if budget_seconds is None else budget_seconds
    roster, error = read_roster()
    due = queue(roster)
    report = SweepReport(due=len(due), roster_error=error)
    if not due or limit <= 0:
        return report
    clock = roster_triage._clock
    run_deadline = clock() + budget_seconds
    wanted = target_barrios()
    cmd = roster_triage._make_cmd()
    fetcher = roster_triage._BudgetFetcher(roster_triage.build_fetcher(
        timeout=roster_triage.BUDGETED_REQUEST_TIMEOUT, max_retries=roster_triage.BUDGETED_MAX_RETRIES))
    try:
        for url, why in due[:limit]:
            left = run_deadline - clock()
            if left < MIN_START_SECONDS and report.checked:
                break
            old = RosterCandidate.objects.filter(url=url).first()
            before = (old.status, verdict_kind(old.reason)) if old else None
            _start(url, old)
            fetcher.start(clock() + min(left, SITE_SECONDS))
            outcome = roster_triage.triage_url(url, fetcher, cmd)
            if fetcher.tripped:
                if left < SITE_SECONDS and report.checked:
                    # Cut by the run, not by its own cap: as if it had not started; first in the next cycle.
                    _undo_start(url, old)
                    break
                outcome = roster_triage.TriageOutcome(
                    url=url, name=outcome.name, base_url=outcome.base_url, bucket="needs_review",
                    platform=outcome.platform,
                    reason=(f"triage stopped at the {SITE_SECONDS}s per-site time limit (slow, unreachable or "
                            "very large site). Approve re-checks it; Reject drops it."))
            try:
                result = _record(_settle(outcome, wanted), before, cmd, report)
            except Exception as exc:    # one site must not end the sweep
                report.errors.append(f"{url} {type(exc).__name__}")
                result = "error"
            logs.event("roster_check", url=url, why=why, result=result, platform=str(outcome.platform or ""),
                       listings=outcome.listing_count, reason=outcome.reason[:300])
    finally:
        fetcher.close()
    return report
