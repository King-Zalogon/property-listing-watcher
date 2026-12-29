"""Queue roster candidates for human review, offline (no crawl, no activation).

Today a candidate becomes a watched site through `sync_roster` (a live triage
whose clean passes are onboarded by the add_site gates, Issue #108) or through
a "watch this site" request. Candidates listed in `batch_candidates.yaml` or in
a local roster file that nobody has evaluated yet were invisible to the review
queues. This step writes each new one as a needs-review `RosterCandidate`, so it
shows on the Candidates page and is mirrored to the web viewer by
`publish_candidates` (source 'roster').

It never fetches anything and never creates a Site. Activation stays human:
Approve re-checks the site with a fresh dry-run before onboarding it.
URLs already known as a Site (www/apex-insensitive) or as a RosterCandidate,
in any status, are skipped, and at most `limit` rows are written per run.
"""
from pathlib import Path

import yaml
from django.conf import settings

from ..models import RosterCandidate
from .agency_list import db_site_urls, normalize_url, parse_list

DEFAULT_LIMIT = 10
MAX_LIMIT = 50
QUEUED_REASON = ("Queued from the candidate list, not evaluated yet. Nothing was crawled: "
                 "Approve runs a fresh check before the site is enabled; Reject drops it.")


def review_entries():
    """Reserved for individual, rate-limited checks, never automatic onboarding."""
    path = Path(settings.BASE_DIR) / "batch_candidates.yaml"
    entries = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else []
    return {normalize_url(entry["url"]): entry for entry in entries or [] if entry.get("review_only")}


def read_batch_urls(path):
    """Normalized URLs from a batch_candidates.yaml-style list, in file order."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or []
    return [normalize_url(e.get("url")) for e in data if isinstance(e, dict) and e.get("url")]


def read_roster_file(path):
    """Normalized URLs from a local agencies.txt-style file, sorted."""
    return sorted(parse_list(Path(path).read_text(encoding="utf-8")))


def queue_candidates(urls, limit=DEFAULT_LIMIT, known=()):
    """Write up to ``limit`` new URLs as needs-review candidates.

    ``known`` holds extra normalized URLs to skip (e.g. existing site requests).
    Returns ``{"queued": [...], "skipped_known": n, "deferred": n}``.
    """
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"queue limit must be between 1 and {MAX_LIMIT}.")
    seen = db_site_urls() | set(RosterCandidate.objects.values_list("url", flat=True))
    seen |= {normalize_url(u) for u in known}
    fresh, skipped = [], 0
    for url in dict.fromkeys(normalize_url(u) for u in urls):
        if not url:
            continue
        if url in seen:
            skipped += 1
        else:
            fresh.append(url)
    queued = []
    for url in fresh[:limit]:
        _, created = RosterCandidate.objects.get_or_create(
            url=url, defaults={"status": RosterCandidate.Status.NEEDS_REVIEW, "reason": QUEUED_REASON})
        if created:
            queued.append(url)
    return {"queued": queued, "skipped_known": skipped, "deferred": len(fresh) - len(queued)}
