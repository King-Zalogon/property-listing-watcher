"""Process "please watch this site" requests made in the web viewer.

Each pending request is triaged exactly like a public-roster candidate
(services/roster_triage.triage_url): detect the platform, dry-run a crawl
(robots.txt + rate limit enforced), apply the add_site auto-approve gates.
  approved      -> Site created enabled   -> request 'onboarded'
  needs_review  -> RosterCandidate (Candidates page on the laptop) -> 'needs_review'
  rejected      -> RosterCandidate kept for the record             -> 'rejected'
Human-in-the-loop is preserved: anything short of a clean pass waits for the
user on the laptop.
"""
import ipaddress
import socket
from dataclasses import dataclass, field
from datetime import timedelta
from urllib.parse import urlsplit

from django.utils import timezone

from ..fetch.fetcher import build_fetcher
from ..models import Site
from ..services.agency_list import normalize_url
from ..services.roster_triage import _make_cmd, _onboard, _persist_candidate, triage_url

MAX_PER_CYCLE = 5  # each one is a live crawl at >=5s per request
# A request still "processing" after this long was interrupted (laptop slept
# or crashed mid-check): it goes back to the queue.
STALE_PROCESSING = timedelta(hours=2)


@dataclass
class RequestsReport:
    processed: list = field(default_factory=list)   # (url, status, result)

    def line(self):
        if not self.processed:
            return "site requests: none pending"
        return "site requests: " + "; ".join(f"{u} -> {s}" for u, s, _ in self.processed)


def _known_site(url):
    host = url.split("://", 1)[-1].removeprefix("www.").rstrip("/")
    for site in Site.objects.all():
        if site.base_url.split("://", 1)[-1].removeprefix("www.").rstrip("/") == host:
            return site
    return None


def _private_host(url, resolve=socket.getaddrinfo):
    """True when the URL's host is (or resolves to) a private, loopback or
    link-local address: never point the laptop's crawler at its own network."""
    host = urlsplit(url).hostname or ""
    try:
        addrs = {info[4][0] for info in resolve(host, None)}
    except OSError:
        return False  # unresolvable: the triage reports it as unreachable
    return any(ipaddress.ip_address(a.split("%")[0]).is_private
               or ipaddress.ip_address(a.split("%")[0]).is_loopback
               or ipaddress.ip_address(a.split("%")[0]).is_link_local for a in addrs)


def _set(client, req_id, **values):
    client.update("site_requests", {"id": f"eq.{req_id}"},
                  {**values, "updated_at": timezone.now().isoformat()})


def process_site_requests(client, fetcher=None, triage=triage_url, limit=MAX_PER_CYCLE,
                          is_private=_private_host):
    """Handle up to ``limit`` pending requests; returns a RequestsReport."""
    report = RequestsReport()
    stale = (timezone.now() - STALE_PROCESSING).isoformat()
    client.update("site_requests", {"status": "eq.processing", "updated_at": f"lt.{stale}"},
                  {"status": "pending", "updated_at": timezone.now().isoformat()})
    pending = client.select("site_requests", {"status": "eq.pending", "order": "requested_at.asc",
                                              "limit": str(limit)})
    if not pending:
        return report
    owns_fetcher = fetcher is None
    fetcher = fetcher or build_fetcher()
    cmd = _make_cmd()
    try:
        for req in pending:
            url = normalize_url(req["url"])
            _set(client, req["id"], status="processing")
            try:
                existing = _known_site(url)
                if is_private(url):
                    status, result, site_id = "rejected", "Private or local network address: not crawled.", None
                elif existing:
                    status, result, site_id = "onboarded", f"Already watched as {existing.name}.", existing.id
                else:
                    o = triage(url, fetcher, cmd)
                    cand = _persist_candidate(o)
                    site_id = None
                    if o.bucket == "approved":
                        site = _onboard(o, cmd)
                        cand.site = site
                        cand.save(update_fields=["site"])
                        status, site_id = "onboarded", site.id
                        result = f"Now watched: {o.reason}"
                    elif o.bucket == "needs_review":
                        status, result = "needs_review", f"{o.reason} Review it on the laptop's Candidates page."
                    else:
                        status, result = "rejected", o.reason
            except Exception as exc:  # never let one request break the cycle
                status, result, site_id = "error", f"{type(exc).__name__}: {exc}"[:300], None
            _set(client, req["id"], status=status, result=result[:1000], site_id=site_id)
            report.processed.append((url, status, result))
    finally:
        if owns_fetcher:
            fetcher.close()
    return report
