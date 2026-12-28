"""Validated catalog GETs. Never cache raw HTML, credentials or search POSTs."""
import json
from datetime import timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

from django.utils import timezone

from ..models import CatalogCache

MAX_ENTRIES = 200
MAX_BYTES = 8 * 1024 * 1024
RECONCILE = timedelta(days=7)


def validator(headers):
    tag = headers.get("etag", "")
    opaque = tag.removeprefix("W/")
    if len(opaque) >= 2 and opaque[0] == opaque[-1] == '"' and len(tag) <= 512:
        if all(33 <= ord(c) <= 126 and c != '"' for c in opaque[1:-1]):
            return {"if-none-match": tag}
    modified = headers.get("last-modified", "")
    try:
        if len(modified) <= 80 and modified.isascii() and modified.isprintable() and parsedate_to_datetime(modified):
            return {"if-modified-since": modified}
    except (TypeError, ValueError, OverflowError):
        pass
    return {}


def public(response, url):
    # Do not forward validators across redirects or reuse session variants.
    headers = response.headers
    vary = {field.strip().lower() for field in headers.get("vary", "").split(",")}
    control = headers.get("cache-control", "").lower()
    return (str(response.url) == url and "set-cookie" not in headers
            and not {"cookie", "authorization"}.intersection(response.request.headers)
            and vary <= {"", "accept", "user-agent", "accept-encoding"}
            and "no-store" not in control and "private" not in control)


class Conditional:
    def __init__(self, client, signature, force=False):
        self.client = client
        self.signature = signature
        self.now = timezone.now()
        self.old = CatalogCache.objects.filter(site=client.site).first()
        self.full = force or not self.old or self.now - self.old.reconciled_at >= RECONCILE
        self.entries = {}
        self.size = self.hits = 0

    def remember(self, key, entry):
        size = len(json.dumps(entry)) + len(key) + 8
        if len(self.entries) < MAX_ENTRIES and self.size + size <= MAX_BYTES:
            self.entries[key] = entry
            self.size += size

    def get(self, url, parse):
        from .catalog import Page, digest

        fetcher = self.client.fetcher
        request = fetcher._client.build_request("GET", url)
        headers = request.headers
        eligible = (not urlsplit(url).username and "cookie" not in headers and "authorization" not in headers)
        key = digest([self.signature, url, headers.get("accept"), headers.get("accept-encoding"),
                      headers.get("user-agent")])
        saved = None
        if eligible and not self.full and isinstance(self.old.entries, dict):
            saved = self.old.entries.get(key)
        page = None
        conditional = {}
        if isinstance(saved, dict):
            try:
                data = saved["page"]
                check = saved["headers"]
                expected = validator({"etag": check.get("if-none-match", ""),
                                      "last-modified": check.get("if-modified-since", "")})
                if (check and check == expected
                        and saved["checksum"] == digest([key, check, data]) and data["status"] == 200):
                    page = Page.decode(data)
                    conditional = check
            except (KeyError, TypeError, ValueError, ArithmeticError, AttributeError):
                pass
        response = self.client.get(url, headers=conditional)
        if response.status_code == 304:
            if page and public(response, str(request.url)):
                supplied = "etag" in response.headers or "last-modified" in response.headers
                if not supplied or validator(response.headers) == conditional:
                    self.remember(key, saved)
                    self.hits += 1
                    if fetcher._crawl_telemetry:
                        fetcher._crawl_telemetry.validated_pages += 1
                    return page
            response = self.client.get(url)
        if response.status_code != 200:
            return Page(response.status_code, [], {})
        page = Page(200, *parse(response.text))
        check = validator(response.headers)
        if eligible and check and public(response, str(request.url)) and (page.rows or page.meta.get("end")):
            data = page.encode()
            self.remember(key, {"headers": check, "page": data, "checksum": digest([key, check, data])})
        return page

    def commit(self):
        if not self.entries:
            if self.old:
                self.old.delete()
            return
        CatalogCache.objects.update_or_create(site=self.client.site, defaults={
            "entries": self.entries, "reconciled_at": self.now if self.full else self.old.reconciled_at,
        })
