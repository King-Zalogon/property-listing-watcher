"""The opt-in e-mail digest for the other people with access (Issue #164).

One e-mail per person per run, counts only: "3 new matches, 1 price drop", a link to the viewer and how to
switch it off. Never an address, a price or a link to a listing. The owner has the Windows toast / own e-mail
alerts and is left out. Nothing is sent when nothing is new; a person who has just opted in starts counting from
that moment (no flood of old matches). Delivery uses the laptop's own SMTP settings (PW_SMTP_*): no extra service
and no extra secret. A failed or impossible delivery is retried on the next run (digest_sent_at stays put).
"""
import logging
from datetime import datetime

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ..models import Listing, ListingStatus
from ..notify.email import send_mail
from ..services.price_history import price_points
from .client import CloudError

log = logging.getLogger(__name__)


def count_changes(listing_ids, since, with_drops=True):
    """(new, drops): of these listings, how many first appeared after ``since`` and how many had a price
    drop after it (a point lower than the one before it, in the same currency)."""
    new = drops = 0
    live = [ListingStatus.ACTIVE, ListingStatus.RESERVED]
    for listing in Listing.objects.filter(id__in=listing_ids, status__in=live):
        if listing.first_seen and listing.first_seen > since:
            new += 1
            continue
        if not with_drops:
            continue
        points = price_points(listing)
        for prev, point in zip(points, points[1:], strict=False):
            if point.at > since and point.currency == prev.currency and point.price < prev.price:
                drops += 1
                break
    return new, drops


def _plural(n, one, many):
    return f"{n} {one if n == 1 else many}"


def summary(new, drops):
    parts = []
    if new:
        parts.append(_plural(new, "new match", "new matches"))
    if drops:
        parts.append(_plural(drops, "price drop", "price drops"))
    return ", ".join(parts)


def digest_text(new, drops):
    web = settings.WATCHER.get("WEB_URL") or "your Property Watcher viewer"
    return (f"Property Watcher: {summary(new, drops)} for your searches since the last digest.\n\n"
            f"Open {web} to see them.\n\n"
            "You get this e-mail because you turned the digest on. To stop it, open Account in the viewer and "
            "switch it off.\n")


def _as_datetime(value):
    if not value:
        return None
    return value if isinstance(value, datetime) else parse_datetime(value)


def send_digests(client, report, sets, owner, now=None, sender=send_mail):
    """For every opted-in person but the owner: count what is new for them and send one e-mail if there is
    anything. ``sets`` is ``{user_id: {listing_id: [search names]}}`` (user_match_sets). Returns e-mails sent."""
    now = now or timezone.now()
    try:
        states = client.select("user_state", {"select": "user_id,prefs,digest_sent_at"})
    except CloudError as exc:      # the table or column is not there yet: the rest of the sync still runs
        report.warnings.append(f"digests skipped ({exc})")
        return 0
    sent = 0
    for state in states:
        user_id, prefs = state["user_id"], state.get("prefs") or {}
        if user_id == owner or prefs.get("digest") is not True:
            continue
        since = _as_datetime(state.get("digest_sent_at"))
        if since is None:                       # just opted in: count from now on, send nothing yet
            client.update("user_state", {"user_id": f"eq.{user_id}"}, {"digest_sent_at": now.isoformat()})
            continue
        with_drops = prefs.get("digest_drops", True) is not False
        new, drops = count_changes(list(sets.get(user_id, {})), since, with_drops=with_drops)
        if not (new or drops):
            continue
        try:
            email = client.rpc("email_for_user_id", {"p_user": user_id})
            if not email:
                report.warnings.append(f"digest for {user_id}: no e-mail address on the account")
                continue
            delivered = sender(email, f"Property Watcher: {summary(new, drops)}", digest_text(new, drops))
        except Exception as exc:                # SMTP down, a bad address...: try again next run
            report.warnings.append(f"digest for {user_id} not sent ({type(exc).__name__})")
            continue
        if not delivered:
            report.warnings.append("digests not sent: SMTP is not configured (PW_SMTP_* in .env)")
            return sent
        client.update("user_state", {"user_id": f"eq.{user_id}"}, {"digest_sent_at": now.isoformat()})
        sent += 1
    return sent
