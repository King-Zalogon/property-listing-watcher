"""robots.txt handling — checked every run (kickstart §3.1).

A missing or empty robots.txt (e.g. Hakim returns 404) means nothing is
disallowed; we still rate-limit politely via the Fetcher.
"""
from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser

from django.utils import timezone


class RobotsPolicy:
    """Allow/deny decisions for one site's robots.txt body (or allow-all)."""

    def __init__(self, body, user_agent):
        self.user_agent = user_agent
        self._allow_all = not (body and body.strip())
        self._parser = RobotFileParser()
        if not self._allow_all:
            self._parser.parse(body.splitlines())

    def allowed(self, url):
        if self._allow_all:
            return True
        return self._parser.can_fetch(self.user_agent, url)


def load_robots(fetcher, site):
    """Fetch + cache the site's robots.txt and return a RobotsPolicy.

    The robots.txt request itself is exempt from the robots check.
    """
    url = urljoin(site.base_url, "/robots.txt")
    body = ""
    try:
        resp = fetcher.get(url, check_robots=False)
        if resp.status_code == 200 and resp.text.strip():
            body = resp.text
    except Exception:
        # Network trouble fetching robots: fail safe to allow-all is wrong;
        # fail safe to deny would halt everything. Treat as allow-all but the
        # caller still throttles. (Hakim has no robots.txt anyway.)
        body = ""

    site.robots_body = body
    site.robots_checked_at = timezone.now()
    # Only persist for a real (saved) site; transient sites used by add_site
    # dry-runs must not touch the DB.
    if site.pk:
        site.save(update_fields=["robots_body", "robots_checked_at"])
    return RobotsPolicy(body, fetcher.user_agent)
