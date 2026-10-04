"""Platform-agnostic HTTP fetching: honest UA, polite rate limit, retry/backoff.

``Fetcher`` is the bare transport (throttle + retry). ``SiteClient`` binds a
Fetcher to one Site and enforces that site's robots.txt on every request.
"""
import time

import httpx

from watcher.services import crawl_lock

from .robots import load_robots

# Transient statuses worth a backoff+retry.
_RETRY_STATUSES = {429, 500, 502, 503, 504}


class RobotsDisallowed(Exception):
    """Raised when a URL is disallowed by the site's robots.txt."""


class Fetcher:
    def __init__(self, user_agent, delay_seconds=5.0, timeout=30.0, max_retries=3):
        self.user_agent = user_agent
        self.delay = delay_seconds
        self.max_retries = max_retries
        self._client = httpx.Client(
            headers={"User-Agent": user_agent},
            timeout=timeout,
            follow_redirects=True,
        )
        self._last_request = 0.0

    def _throttle(self):
        wait = self.delay - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)

    def get(self, url, headers=None, check_robots=True):
        # check_robots is honored by SiteClient; the bare Fetcher ignores it.
        self._throttle()
        last_exc = None
        for attempt in range(1, self.max_retries + 1):
            from django.conf import settings

            state_lease_check = settings.WATCHER.get("STATE_LEASE_CHECK")
            if state_lease_check:
                state_lease_check()
            crawl_lock.heartbeat()  # Issue #61: a live, progressing crawl is never taken over
            try:
                resp = self._client.get(url, headers=headers)
                self._last_request = time.monotonic()
                crawl_lock.heartbeat()
                if resp.status_code in _RETRY_STATUSES and attempt < self.max_retries:
                    time.sleep(self.delay * attempt)
                    continue
                return resp
            except httpx.RequestError as exc:
                last_exc = exc
                self._last_request = time.monotonic()
                if attempt < self.max_retries:
                    time.sleep(self.delay * attempt)
        raise last_exc

    def post_json(self, url, payload):
        """A read-only search query sent as a JSON POST (Issue #93). Same politeness as ``get``: the
        shared throttle, the honest User-Agent, retry/backoff and the crawl-lock heartbeat. Callers
        must only use it for queries that change nothing on the site (``SiteClient.post_json`` is
        reached only through an api spec that declares ``read_only``)."""
        self._throttle()
        last_exc = None
        for attempt in range(1, self.max_retries + 1):
            crawl_lock.heartbeat()
            try:
                resp = self._client.post(url, json=payload, headers={"Accept": "application/json"})
                self._last_request = time.monotonic()
                crawl_lock.heartbeat()
                if resp.status_code in _RETRY_STATUSES and attempt < self.max_retries:
                    time.sleep(self.delay * attempt)
                    continue
                return resp
            except httpx.RequestError as exc:
                last_exc = exc
                self._last_request = time.monotonic()
                if attempt < self.max_retries:
                    time.sleep(self.delay * attempt)
        raise last_exc

    def close(self):
        self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class SiteClient:
    """A Fetcher bound to one Site, enforcing its robots.txt every request."""

    def __init__(self, fetcher, site):
        self.fetcher = fetcher
        self.site = site
        self.robots = load_robots(fetcher, site)

    def get(self, url):
        if not self.robots.allowed(url):
            raise RobotsDisallowed(url)
        return self.fetcher.get(url, check_robots=True)

    def post_json(self, url, payload):
        """Read-only JSON search query; robots.txt is enforced exactly as for ``get``."""
        if not self.robots.allowed(url):
            raise RobotsDisallowed(url)
        return self.fetcher.post_json(url, payload)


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
    )
