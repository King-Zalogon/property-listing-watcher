"""Canary crawl: one catalog page per site between the full runs (Issue #250).

A full crawl reads every page of every site once a day. The canary reads only the **first catalog page** of each
enabled, unpaused site (plus its robots.txt), computes the page's structural shape (``fetch/shape.py``) and feeds
``services/drift.observe``, so a redesign shows up within hours instead of at the next full run. It never parses a
catalog into the database. The politeness rules are the crawler's own: robots.txt, the honest User-Agent, >= 5 s
between requests, one crawl at a time (``crawl_lock``).
"""
from dataclasses import dataclass

from django.conf import settings

from ..fetch.fetcher import SiteClient
from ..models import Site
from . import drift
from .ingest import build_adapter


class _Stop(BaseException):
    """Raised by the one-page client to end the adapter's walk after the first catalog page."""


class _FirstPageOnly:
    """Wraps a ``SiteClient``: the first ``get`` goes out, anything after it ends the crawl."""

    def __init__(self, inner):
        self.inner = inner
        self.entry_url = None

    def get(self, url):
        if self.entry_url is not None:
            raise _Stop
        self.entry_url = url
        return self.inner.get(url)

    def post_json(self, url, payload):
        if self.entry_url is not None:
            raise _Stop
        self.entry_url = url
        return self.inner.post_json(url, payload)


@dataclass
class CanaryResult:
    site: Site
    url: str = ""
    similarity: float | None = None
    flagged: bool = False
    note: str = ""


def check_site(site, fetcher):
    """Read the site's first catalog page and record its shape. Returns a CanaryResult."""
    result = CanaryResult(site)
    try:
        with fetcher.crawl_context(site, settings.WATCHER["SITE_CRAWL_BUDGET_SECONDS"]) as telemetry:
            client = _FirstPageOnly(SiteClient(fetcher, site))
            try:
                build_adapter(site, client).crawl()
            except _Stop:
                pass
        result.url = client.entry_url or ""
    except Exception as exc:  # noqa: BLE001 - one site's failure never stops the others
        result.note = f"{type(exc).__name__}: {exc}"
        return result
    if not telemetry.entry_shape:
        result.note = "no readable catalog page"
        return result
    # clean=False: a canary parsed nothing, so it can never count toward adopting a new structure.
    row = drift.observe(site, telemetry.entry_shape, clean=False)
    result.similarity, result.flagged = row.similarity, row.flagged
    return result


def run_canary(fetcher, only=None):
    """Canary every enabled, unpaused site (or those whose name contains ``only``). Returns [CanaryResult]."""
    sites = Site.objects.filter(enabled=True).select_related("health").order_by("name")
    if only:
        sites = sites.filter(name__icontains=only)
    return [check_site(s, fetcher) for s in sites if not (getattr(s, "health", None) and s.health.paused)]
