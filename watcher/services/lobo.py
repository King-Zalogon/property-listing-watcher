"""Owner approval #462. Called under the watch lock before selecting enabled sites."""
from django.db import transaction
from django.utils import timezone

from ..job_limits import JOB_INTERVAL
from ..models import RosterCandidate, Site, SiteHealth
from ..platforms.lobo import BASE, NAME
from .site_identity import find_existing_site
from .site_quality import PROBATION_RUNS


@transaction.atomic
def register_approved_lobo(site_filter):
    if site_filter and site_filter.casefold() not in NAME.casefold():
        return
    candidate = RosterCandidate.objects.filter(url=BASE).first()
    if candidate is None:
        if not site_filter or site_filter.casefold() != NAME.casefold():
            return
    elif candidate.decided_at or candidate.site_id or candidate.status != RosterCandidate.Status.NEEDS_REVIEW:
        return
    if find_existing_site(BASE):
        return
    now = timezone.now()
    if candidate and candidate.checked_at and candidate.checked_at + JOB_INTERVAL > now:
        return
    site = Site.objects.create(name=NAME, base_url=BASE, enabled=True)
    SiteHealth.objects.create(site=site, probation_runs_left=PROBATION_RUNS)
    RosterCandidate.objects.update_or_create(url=BASE, defaults={
        "site": site, "platform": site.platform, "status": RosterCandidate.Status.APPROVED,
        "decided_at": now, "reason": "Owner approved (#462). Script catalog on probation.",
    })
