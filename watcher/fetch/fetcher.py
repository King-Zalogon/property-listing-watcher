"""Platform-agnostic HTTP fetching: honest UA, polite rate limit, retry/backoff.

``Fetcher`` is the bare transport (throttle + retry). ``SiteClient`` binds a
Fetcher to one Site and enforces that site's robots.txt on every request.
"""
import json
import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

import httpx

from watcher.services import crawl_lock

from . import snapshots
from .exceptions import CrawlBudgetExceeded
from .netguard import check_url
from .politeness import HostPacer, parse_retry_after
from .robots import load_robots
from .shape import page_shape

# Transient statuses worth a backoff+retry.
_RETRY_STATUSES = {429, 500, 502, 503, 504}
# Redirects followed by hand, so each hop can be checked against the netguard (Issue #161).
_REDIRECT_STATUSES = {301, 302, 303, 307, 308}
_MAX_REDIRECTS = 5
logger = logging.getLogger(__name__)


@dataclass
class CrawlTelemetry:
    site_name: str
    started_at: float
    deadline: float
    requests_attempted: int = 0
    pages_fetched: int = 0
    retry_count: int = 0
    http_error_count: int = 0
    absent_robots: int = 0
    planned_wait_seconds: float = 0.0
    last_progress: str = ""
    transferred_bytes: int = 0
    validated_pages: int = 0
    entry_not_modified: bool = False
    # Structural fingerprint of the first catalog page read in this crawl (Issue #250); None until then.
    entry_shape: list = None
    # The scrubbed answers of this crawl (Issue #223), kept for a raw snapshot: see fetch/snapshots.py.
    pages: list = field(default_factory=list)

    @property
    def elapsed_seconds(self):
        return max(0.0, time.monotonic() - self.started_at)

    def check_deadline(self):
        if time.monotonic() >= self.deadline:
            raise CrawlBudgetExceeded(
                f"site crawl exceeded its {self.deadline - self.started_at:.0f}s budget"
            )


class RobotsDisallowed(Exception):
    """Raised when a URL is disallowed by the site's robots.txt."""


class Fetcher:
    def __init__(self, user_agent, delay_seconds=5.0, timeout=30.0, max_retries=3, guard=None, transport=None):
        self.user_agent = user_agent
        self.delay = delay_seconds
        self.max_retries = max_retries
        # ``guard(url)`` raises when a URL must not be fetched (netguard.check_url): applied to the first
        # URL and to every redirect hop. None = no check (offline tests); build_fetcher() turns it on.
        self.guard = guard
        extra = {"transport": transport} if transport is not None else {}
        self._client = httpx.Client(
            headers={"User-Agent": user_agent},
            timeout=timeout,
            follow_redirects=self.guard is None,
            **extra,
        )
        self._last_request = 0.0
        self.pacer = HostPacer(delay_seconds)   # per-host Crawl-delay and adaptive backoff (Issue #251)
        self._crawl_telemetry = None
        self._limits = []
        self.site_seconds_left = {}

    @contextmanager
    def crawl_context(self, site, budget_seconds):
        """Track one sequential site's request costs and enforce its deadline."""
        started = time.monotonic()
        telemetry = CrawlTelemetry(
            site_name=site.name, started_at=started, deadline=started + budget_seconds,
        )
        previous = self._crawl_telemetry
        self._crawl_telemetry = telemetry
        try:
            yield telemetry
        finally:
            self.site_seconds_left[getattr(site, "pk", None)] = max(0, telemetry.deadline - time.monotonic())
            self._crawl_telemetry = previous

    @contextmanager
    def optional_budget(self, seconds, attempts):
        """Nested detail/repair limits count wire attempts, including redirects and retries."""
        deadline = time.monotonic() + seconds
        if self._crawl_telemetry is not None:
            deadline = min(deadline, self._crawl_telemetry.deadline)
        self._limits.append([deadline, attempts])
        try:
            yield
        finally:
            self._limits.pop()

    def _check_optional(self, wait=0):
        for deadline, remaining in self._limits:
            if remaining <= 0 or time.monotonic() + wait >= deadline:
                raise CrawlBudgetExceeded("optional request budget exhausted")

    def _wait(self, seconds):
        self._check_optional(seconds)
        time.sleep(seconds)

    def _before_request(self):
        self._check_optional()
        if self._crawl_telemetry is not None:
            self._crawl_telemetry.check_deadline()

    def _record_request_attempt(self):
        self._check_optional()
        for limit in self._limits:
            limit[1] -= 1
        telemetry = self._crawl_telemetry
        if telemetry is None:
            return None
        telemetry.requests_attempted += 1
        return telemetry

    def _record_request_progress(self, telemetry):
        if telemetry is None:
            return
        telemetry.last_progress = f"request {telemetry.pages_fetched + 1} completed"
        telemetry.pages_fetched += 1
        event = {
            "event": "site_crawl_progress",
            "site_name": telemetry.site_name,
            "elapsed_seconds": round(telemetry.elapsed_seconds, 2),
            "pages_fetched": telemetry.pages_fetched,
            "requests_attempted": telemetry.requests_attempted,
            "retry_count": telemetry.retry_count,
            "http_error_count": telemetry.http_error_count,
            "last_progress": telemetry.last_progress,
        }
        logger.info("site_crawl_progress %s", json.dumps(event, ensure_ascii=False))

    def _throttle(self, url=None):
        now = time.monotonic()
        floor_wait = max(0.0, self.delay - (now - self._last_request))
        wait = floor_wait
        planned = 0.0
        if url is not None:
            host = _site_host(url)
            wait = max(wait, self.pacer.wait_seconds(host, now))
            # Regular catalog pacing is already in historical medians. Optional
            # detail requests add a separate floor. Never subtract adaptive backoff.
            planned = max(floor_wait, self.pacer.policy_wait_seconds(host, now))
            if not self._limits:
                planned -= floor_wait
        if wait > 0:
            self._wait(wait)
            if planned and self._crawl_telemetry is not None:
                self._crawl_telemetry.planned_wait_seconds += min(planned, max(0.0, time.monotonic() - now))

    def _count_body(self, response):
        if self._crawl_telemetry is not None:
            # httpx counts compressed bytes on the wire. MockTransport may
            # supply already-buffered content without advancing that counter.
            self._crawl_telemetry.transferred_bytes += response.num_bytes_downloaded or len(response.content)

    def _note_answer(self, url, resp, started):
        """Feed the host pacer (status, how long it took, Retry-After) and keep the crawl's first page shape."""
        telemetry = self._crawl_telemetry
        self._count_body(resp)
        if telemetry is not None and telemetry.entry_shape is None and resp.status_code == 304:
            telemetry.entry_not_modified = True
        if (telemetry is not None and not telemetry.entry_not_modified
                and telemetry.entry_shape is None and resp.status_code == 200
                and not urlsplit(str(url)).path.endswith("/robots.txt")):
            telemetry.entry_shape = page_shape(resp.text, resp.headers.get("content-type", ""))
        self.pacer.record(_site_host(url), resp.status_code, time.monotonic() - started,
                          parse_retry_after(resp.headers.get("retry-after")))

    def get(self, url, headers=None, check_robots=True, redirect_guard=None):
        # check_robots is honored by SiteClient; the bare Fetcher ignores it.
        # redirect_guard(source, target) is called before each redirected target.
        self._throttle(url)
        last_exc = None
        for attempt in range(1, self.max_retries + 1):
            self._before_request()
            from django.conf import settings

            state_lease_check = settings.WATCHER.get("STATE_LEASE_CHECK")
            if state_lease_check:
                state_lease_check()
            crawl_lock.heartbeat()  # Issue #61: a live, progressing crawl is never taken over
            try:
                telemetry = self._crawl_telemetry
                started = time.monotonic()
                resp = self._send_get(url, headers, redirect_guard=redirect_guard)
                self._last_request = time.monotonic()
                self._note_answer(url, resp, started)
                crawl_lock.heartbeat()
                if resp.status_code >= 400 and telemetry is not None:
                    telemetry.http_error_count += 1
                    if (not check_robots and resp.status_code in (404, 410)
                            and urlsplit(str(url)).path == "/robots.txt" and resp.url.path == "/robots.txt"):
                        telemetry.absent_robots += 1
                if resp.status_code in _RETRY_STATUSES and attempt < self.max_retries:
                    if telemetry is not None:
                        telemetry.retry_count += 1
                    self._wait(max(self.delay * attempt, self.pacer.gap(_site_host(url))))
                    continue
                self._record_request_progress(telemetry)
                if resp.status_code != 304:
                    snapshots.record(telemetry, "GET", url, resp)
                return resp
            except httpx.RequestError as exc:
                last_exc = exc
                self._last_request = time.monotonic()
                self.pacer.record(_site_host(url), None)
                if self._crawl_telemetry is not None:
                    self._crawl_telemetry.http_error_count += 1
                if attempt < self.max_retries:
                    if self._crawl_telemetry is not None:
                        self._crawl_telemetry.retry_count += 1
                    self._wait(max(self.delay * attempt, self.pacer.gap(_site_host(url))))
        raise last_exc

    def _send_get(self, url, headers, redirect_guard=None):
        """Follow redirects manually when a network or site-policy guard is active."""
        if self.guard is None and redirect_guard is None:
            self._before_request()
            self._record_request_attempt()
            return self._client.get(url, headers=headers)

        current_url = url
        current_prechecked = False
        for _ in range(_MAX_REDIRECTS + 1):
            self._before_request()
            if self.guard is not None and not current_prechecked:
                self.guard(current_url)
            current_prechecked = False
            self._record_request_attempt()
            resp = self._client.get(current_url, headers=headers, follow_redirects=False)
            location = resp.headers.get("location")
            if resp.status_code not in _REDIRECT_STATUSES or not location:
                return resp

            self._count_body(resp)
            if headers:
                headers = {k: v for k, v in headers.items() if k.lower() not in ("if-none-match", "if-modified-since")}
            target_url = urljoin(str(resp.url), location)
            if self.guard is not None:
                self.guard(target_url)
            if redirect_guard is not None:
                redirect_guard(str(resp.url), target_url)
            current_url = target_url
            current_prechecked = self.guard is not None

        raise httpx.TooManyRedirects(f"more than {_MAX_REDIRECTS} redirects", request=resp.request)

    def post_json(self, url, payload):
        """A read-only search query sent as a JSON POST (Issue #93). Same politeness as ``get``: the
        shared throttle, the honest User-Agent, retry/backoff and the crawl-lock heartbeat. Callers
        must only use it for queries that change nothing on the site (``SiteClient.post_json`` is
        reached only through an api spec that declares ``read_only``)."""
        self._throttle(url)
        last_exc = None
        for attempt in range(1, self.max_retries + 1):
            self._before_request()
            crawl_lock.heartbeat()
            try:
                if self.guard is not None:
                    self.guard(url)
                telemetry = self._record_request_attempt()
                started = time.monotonic()
                resp = self._client.post(url, json=payload, headers={"Accept": "application/json"})
                self._last_request = time.monotonic()
                self._note_answer(url, resp, started)
                crawl_lock.heartbeat()
                if resp.status_code >= 400 and telemetry is not None:
                    telemetry.http_error_count += 1
                if resp.status_code in _RETRY_STATUSES and attempt < self.max_retries:
                    if telemetry is not None:
                        telemetry.retry_count += 1
                    self._wait(max(self.delay * attempt, self.pacer.gap(_site_host(url))))
                    continue
                self._record_request_progress(telemetry)
                snapshots.record(telemetry, "POST", url, resp, payload)
                return resp
            except httpx.RequestError as exc:
                last_exc = exc
                self._last_request = time.monotonic()
                self.pacer.record(_site_host(url), None)
                if self._crawl_telemetry is not None:
                    self._crawl_telemetry.http_error_count += 1
                if attempt < self.max_retries:
                    if self._crawl_telemetry is not None:
                        self._crawl_telemetry.retry_count += 1
                    self._wait(max(self.delay * attempt, self.pacer.gap(_site_host(url))))
        raise last_exc

    def close(self):
        self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class SiteClient:
    """A Fetcher bound to one Site, enforcing its robots.txt on every redirect hop."""

    def __init__(self, fetcher, site):
        self.fetcher = fetcher
        self.site = site
        self.robots = load_robots(fetcher, site)
        pacer = getattr(fetcher, "pacer", None)     # test doubles may not have one
        if pacer is not None:
            pacer.set_crawl_delay(_site_host(site.base_url), self.robots.crawl_delay)   # never below the floor

    def get(self, url, headers=None):
        if not self.robots.allowed(url):
            raise RobotsDisallowed(url)
        extra = {"headers": headers} if headers else {}
        return self.fetcher.get(url, check_robots=True, redirect_guard=self._check_redirect, **extra)

    def _check_redirect(self, source_url, target_url):
        expected = _site_host(self.site.base_url)
        if _site_host(source_url) != expected or _site_host(target_url) != expected:
            raise RobotsDisallowed(target_url)
        if not self.robots.allowed(target_url):
            raise RobotsDisallowed(target_url)

    def post_json(self, url, payload):
        """Read-only JSON search query; robots.txt is enforced exactly as for ``get``."""
        if not self.robots.allowed(url):
            raise RobotsDisallowed(url)
        return self.fetcher.post_json(url, payload)


def _site_host(url):
    """Return a normalized host, treating www as the apex alias."""
    try:
        host = (urlsplit(str(url)).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def build_fetcher(timeout=None, max_retries=None):
    """Construct a Fetcher from settings.WATCHER policy.

    `timeout`/`max_retries` may only tighten a time-boxed caller's per-request
    cost (the in-app roster sync); the User-Agent and the delay between
    requests always come from settings.
    """
    from django.conf import settings

    cfg = settings.WATCHER
    return Fetcher(
        user_agent=cfg["USER_AGENT"],
        delay_seconds=cfg["REQUEST_DELAY_SECONDS"],
        timeout=timeout if timeout is not None else cfg["REQUEST_TIMEOUT_SECONDS"],
        max_retries=max_retries if max_retries is not None else cfg["MAX_RETRIES"],
        guard=check_url,   # never fetch the local network, whatever a submitted URL or redirect says
    )
