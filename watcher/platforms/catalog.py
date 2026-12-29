"""Normalized catalog page boundary. Only ingest attaches a durable journal."""
import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from ..fetch.fetcher import Fetcher, SiteClient
from ..models import CatalogStage
from .base import ParsedListing
from .conditional import Conditional

REVISION = 2   # raise it when the same page parses into more: stored pages are then read again
MAX_PAGES = 200
MAX_BYTES = 8 * 1024 * 1024
TTL = timedelta(hours=6)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


@dataclass
class Page:
    status: int
    rows: list
    meta: dict

    def encode(self):
        return json.loads(json.dumps(asdict(self), default=str))

    @classmethod
    def decode(cls, data):
        rows = []
        for item in data["rows"]:
            fields = item.copy()
            for key in ("native_price", "covered_m2", "total_m2", "expensas_ars"):
                if fields[key] is not None:
                    fields[key] = Decimal(fields[key])
            rows.append(ParsedListing(**fields))
        return cls(data["status"], rows, data["meta"])


def read_page(adapter, url, parse, *, payload=None, request=None):
    """Parse once at the transport boundary. No raw HTML, API keys or request bodies in staging."""
    def load():
        if request:
            response = request()
        elif payload is not None:
            response = adapter.client.post_json(url, payload)
        elif journal and journal.cache:
            return journal.cache.get(url, parse)
        else:
            response = adapter.client.get(url)
        if response.status_code != 200:
            return Page(response.status_code, [], {})
        return Page(200, *parse(response.text))

    journal = getattr(adapter, "journal", None)
    return journal.read(digest([url, payload]), load) if journal else load()


class Restart(Exception):
    """A previously staged walk no longer matches its source."""


class Journal:
    def __init__(self, adapter, force=False):
        self.site = adapter.site
        config = dict(self.site.site_config)
        config.pop("tokko_theme", None)  # observed, never used for dispatch
        self.signature = digest([REVISION, type(adapter).__name__, self.site.base_url,
                                 config, getattr(adapter, "spec", None)])
        self.cache = None
        client = adapter.client
        if isinstance(client, SiteClient) and isinstance(client.fetcher, Fetcher):
            force = force or getattr(client.fetcher, "full_catalog", False)
            self.cache = Conditional(client, self.signature, force)
        self.records = CatalogStage.objects.filter(site=self.site)
        self.previous = list(self.records.order_by("position"))
        self.started = timezone.now()
        self.position = self.size = 0
        self.skipped = []
        self.enabled = True
        if self.previous:
            first = self.previous[0]
            if (force or first.started_at < self.started - TTL or len(self.previous) > MAX_PAGES
                    or any(r.position != i or r.signature != self.signature for i, r in enumerate(self.previous))):
                self.clear()
            else:
                self.started = first.started_at

    def clear(self):
        self.records.delete()
        self.previous = []

    def read(self, cursor, load):
        position = self.position
        self.position += 1
        if not self.enabled:
            return load()
        if position < len(self.previous):
            saved = self.previous[position]
            if saved.cursor != digest([cursor, saved.page]):
                raise Restart
            self.size += len(json.dumps(saved.page))
            if position in (0, len(self.previous) - 1):
                live = load()
                if live.encode() != saved.page:
                    raise Restart
                return live
            try:
                page = Page.decode(saved.page)
            except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
                raise Restart from exc
            self.skipped.append((load, saved.page))
            return page

        page = load()
        if page.status != 200 or not page.rows:
            self.enabled = False
            return page
        data = page.encode()
        self.size += len(json.dumps(data))
        if self.size > MAX_BYTES or position >= MAX_PAGES:
            self.enabled = False
        else:
            self.records.create(site=self.site, position=position, signature=self.signature,
                                cursor=digest([cursor, data]), page=data, started_at=self.started)
        return page

    def walk(self, adapter):
        adapter.journal = self
        result = adapter.crawl()
        if self.skipped or (self.cache and self.cache.hits):
            if self.position < len(self.previous):
                raise Restart
            # Even unchanged endpoints cannot prove that an absent ID did not
            # move into an interior page. Check every such page before misses.
            ids = {row.publication_id for row in result.listings}
            present = self.site.listings.filter(status__in=["active", "reserved"])
            if result.complete and present.exclude(publication_id__in=ids).exists():
                if self.cache and self.cache.hits:
                    raise Restart
                for load, saved in self.skipped:
                    if load().encode() != saved:
                        raise Restart
        return result


def walk(adapter):
    journal = Journal(adapter)
    try:
        return journal.walk(adapter)
    except Restart:
        journal.clear()
        return Journal(adapter, force=True).walk(adapter)
