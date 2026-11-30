"""robots.txt handling — checked every run (kickstart §3.1).

A missing or empty robots.txt (e.g. Hakim returns 404) means nothing is
disallowed; we still rate-limit politely via the Fetcher.
"""
from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser

from django.utils import timezone

from .exceptions import CrawlBudgetExceeded


class RobotsPolicy:
    """Allow/deny decisions for one site's robots.txt body (or allow-all)."""

    def __init__(self, body, user_agent, *, deny_all=False):
        self.user_agent = user_agent
        self._deny_all = deny_all
        self._allow_all = not (body and body.strip())
        self._parser = RobotFileParser()
        if not self._allow_all:
            self._parser.parse(body.splitlines())

    @classmethod
    def deny_all(cls, user_agent):
        """Represent an unreachable robots.txt separately from an empty file."""
        return cls("", user_agent, deny_all=True)

    @property
    def crawl_delay(self):
        """Seconds the site asks between requests (``Crawl-delay``), or None."""
        if self._deny_all or self._allow_all:
            return None
        delay = self._parser.crawl_delay(self.user_agent)
        return float(delay) if delay else None

    @property
    def sitemaps(self):
        """URLs of the ``Sitemap:`` lines in robots.txt (may be empty)."""
        if self._deny_all or self._allow_all:
            return []
        return list(self._parser.site_maps() or [])

    def allowed(self, url):
        if self._deny_all:
            return False
        if self._allow_all:
            return True
        return self._parser.can_fetch(self.user_agent, url)


def load_robots(fetcher, site):
    """Fetch + cache the site's robots.txt and return a RobotsPolicy.

    The robots.txt request itself is exempt from the robots check.
    """
    url = urljoin(site.base_url, "/robots.txt")
    body = ""
    unreachable = False
    try:
        resp = fetcher.get(url, check_robots=False)
        if resp.status_code == 200 and resp.text.strip():
            body = resp.text
        elif 500 <= resp.status_code <= 599:
            unreachable = True
    except CrawlBudgetExceeded:
        raise
    except Exception:
        # RFC 9309 §2.3.1.4: when robots.txt is unreachable due to network
        # errors, assume complete disallow until its rules can be retrieved.
        unreachable = True

    site.robots_body = body
    site.robots_checked_at = timezone.now()
    # Only persist for a real (saved) site; transient sites used by add_site
    # dry-runs must not touch the DB.
    if site.pk:
        site.save(update_fields=["robots_body", "robots_checked_at"])
    if unreachable:
        return RobotsPolicy.deny_all(fetcher.user_agent)
    return RobotsPolicy(body, fetcher.user_agent)
