"""Catalogs whose only complete list is the sitemap (Issue #72).

Some sites load their result pages in the browser, so the HTML a crawler gets holds the first few listings
whatever the page number. If the public sitemap lists every unit and each unit's own page carries its facts,
the catalog can still be read politely: one request for the list, then each unit's page, a bounded number per
run (never read first, then the longest unread). ``CatalogRecord`` remembers what each page said, so a run
reports the whole known catalog and an interrupted one loses nothing.

What makes this safe to delist from: a unit is only missing when it left a sitemap that was read whole, or its
own page answers 404/410. A stored listing that is still in the sitemap but was not read makes the run
incomplete. Only ingest keeps records (it attaches ``adapter.journal``): a dry run, a canary or an offline
replay reads and writes none.
"""
import re
from contextlib import nullcontext
from dataclasses import asdict, fields
from datetime import timedelta
from decimal import Decimal
from urllib.parse import urljoin, urlsplit

import httpx
from django.utils import timezone

from ..fetch.fetcher import CrawlBudgetExceeded, RobotsDisallowed
from ..fetch.netguard import BlockedTarget
from .base import CrawlResult, ParsedListing
from .catalog import digest

MAX_PER_RUN = 80                     # unit pages per run: about 8 minutes at the 5 s gap
SECONDS_PER_RUN = 600                # inside the site's own 900 s budget
DRY_RUN = 12                         # enough for the quality gates to judge an unsaved site
REFRESH = timedelta(hours=20)        # a unit read more recently than this is not read again
REFRESH_SKIPPED = timedelta(days=30)  # rentals and other records the spec leaves out
MAX_FAILURES = 5                     # in a row: the site is refusing us, or its template changed
_LOC = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>", re.I)

OK, SKIPPED, GONE, FAILED = "ok", "skipped", "gone", "failed"


def unit_urls(xml, base_url, id_regex):
    """{id: url} for the unit pages of a sitemap, on the site's own host, in document order."""
    host = (urlsplit(base_url).hostname or "").removeprefix("www.")
    units = {}
    for url in _LOC.findall(xml or ""):
        parts = urlsplit(url)
        match = re.search(id_regex, parts.path)
        if match and (parts.hostname or "").removeprefix("www.") == host:
            units.setdefault(match.group(1), url)
    return units


def _encode(listing):
    return {key: str(value) if isinstance(value, Decimal) else value for key, value in asdict(listing).items()}


def _decode(row):
    known = {f.name for f in fields(ParsedListing)}
    data = {key: value for key, value in row.items() if key in known}
    for key in ("native_price", "covered_m2", "total_m2", "expensas_ars"):
        if data.get(key) is not None:
            data[key] = Decimal(data[key])
    return ParsedListing(**data)


class _Records:
    """What each unit's page said last time; kept in the database only for a real ingest."""

    def __init__(self, adapter):
        self.site = adapter.site
        self.durable = bool(getattr(adapter, "journal", None) and getattr(self.site, "pk", None))
        self.version = digest([adapter.spec.get("fields"), adapter.spec.get("require"), adapter.spec.get("json")])
        self.now = timezone.now()
        self.rows = {}
        if self.durable:
            from ..models import CatalogRecord

            self.rows = {r.publication_id: r for r in CatalogRecord.objects.filter(site=self.site)}

    def due(self, pid):
        """Sort key of a unit whose page should be read now, or None. Never read comes first."""
        record = self.rows.get(pid)
        if record is None:
            return (0, 0)
        wait = REFRESH_SKIPPED if record.status == SKIPPED else REFRESH
        if record.version == self.version and self.now - record.checked_at < wait:
            return None
        return (1, record.checked_at.timestamp())

    def keep(self, pid, status, listing=None):
        """Remember an answer. A failed read keeps the facts already known."""
        from ..models import CatalogRecord

        record = self.rows.get(pid) or CatalogRecord(site=self.site, publication_id=pid)
        record.status, record.checked_at = status, self.now
        if status == FAILED:
            record.version = record.version or self.version
        else:
            record.version = self.version
            record.row = {**_encode(listing), "read_on": self.now.date().isoformat()} if listing else None
        self.rows[pid] = record
        if self.durable:
            record.save()

    def forget_missing(self, units):
        if self.durable:
            from ..models import CatalogRecord

            CatalogRecord.objects.filter(site=self.site).exclude(publication_id__in=list(units)).delete()

    def listing(self, pid):
        record = self.rows.get(pid)
        if record is None or not record.row or record.status not in (OK, FAILED):
            return None
        listing = _decode(record.row)
        # The day the facts were read: this run may only have confirmed the unit is still listed.
        listing.attribute_sources = {**listing.attribute_sources, "detail_fetched": record.row["read_on"]}
        return listing


def _read(adapter, pid, url):
    """(status, listing) of one unit's page."""
    response = adapter.client.get(url)
    if response.status_code in (404, 410):
        return GONE, None
    if response.status_code != 200:
        return FAILED, None
    record = next((item for item in adapter._json_items(response.text) if str(item.get("id")) == pid), None)
    if record is None:
        return "unreadable", None
    if not adapter.wanted(record):
        return SKIPPED, None
    listing = adapter._build(record, adapter.spec.get("fields", {}))
    if listing is None or listing.publication_id != pid:
        return "unreadable", None
    return OK, listing


def crawl(adapter):
    enum = adapter.spec["enumeration"]
    result = CrawlResult()
    response = adapter.client.get(urljoin(adapter.site.base_url, enum.get("sitemap_url", "/sitemap.xml")))
    result.pages_fetched = 1
    if response.status_code != 200:
        result.note = f"sitemap -> HTTP {response.status_code}"
        return result
    if "</urlset>" not in response.text:
        result.note = "the sitemap is cut short or is not a list of pages"
        return result
    units = unit_urls(response.text, adapter.site.base_url, enum["id_regex"])
    if not units:
        result.anomaly = True
        result.note = "the sitemap lists no unit page"
        return result

    records = _Records(adapter)
    order = {pid: position for position, pid in enumerate(units)}
    due = [(key, order[pid], pid) for pid in units if (key := records.due(pid)) is not None]
    due.sort()
    cap = MAX_PER_RUN if records.durable else DRY_RUN
    budget = getattr(getattr(adapter.client, "fetcher", None), "optional_budget", None)
    failures, unreadable, stopped = 0, 0, ""
    # Twice the cap in attempts: a redirect or a retry costs one too.
    with budget(SECONDS_PER_RUN, 2 * cap) if budget else nullcontext():
        for _, _, pid in due[:cap]:
            try:
                status, listing = _read(adapter, pid, units[pid])
            except CrawlBudgetExceeded:
                stopped = "time budget reached"
                break
            except (httpx.RequestError, RobotsDisallowed, BlockedTarget):
                status, listing = FAILED, None
            result.pages_fetched += 1
            unreadable = unreadable + 1 if status == "unreadable" else 0
            failures = failures + 1 if status in (FAILED, "unreadable") else 0
            records.keep(pid, FAILED if status == "unreadable" else status, listing)
            if unreadable >= MAX_FAILURES:
                result.anomaly = True
                result.note = f"{unreadable} unit pages in a row carry no readable record"
                return result
            if failures >= MAX_FAILURES:
                stopped = f"{failures} unit pages in a row gave no answer"
                break

    result.listings = [listing for pid in units if (listing := records.listing(pid)) is not None]
    unread = [pid for pid in units if pid not in records.rows
              or (records.rows[pid].status == FAILED and not records.rows[pid].row)]
    stored_unread = []
    if getattr(adapter.site, "pk", None):
        stored_unread = list(adapter.site.listings.filter(status__in=["active", "reserved"],
                                                          publication_id__in=unread).values_list("pk", flat=True))
    result.complete = not stored_unread
    records.forget_missing(units)
    result.note = f"sitemap: {len(units)} units, {result.pages_fetched - 1} read now, {len(unread)} not read yet"
    if stopped:
        result.note += f"; stopped: {stopped}"
    if stored_unread:
        result.note += f"; {len(stored_unread)} stored listing(s) among them, so nothing is delisted"
    return result
