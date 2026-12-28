"""Per-host pacing on top of the global request gap (Issue #251).

The ``Fetcher`` already keeps >= 5 s between *any* two requests (one crawl at a time, never concurrent).
``HostPacer`` adds what a good citizen also does for each host:

- honour the ``Crawl-delay`` its robots.txt asks for (capped, so one slow host cannot eat a crawl budget);
- back off when the host struggles (429 / 5xx / very slow answers): the gap to that host doubles up to a cap,
  ``Retry-After`` is honoured, and every healthy answer halves it back toward the floor.

It never goes *below* the floor, so the global politeness rule cannot be weakened from here.
"""
import time
from email.utils import parsedate_to_datetime

MAX_GAP_SECONDS = 60.0          # largest adaptive/Crawl-delay gap between two requests to one host
MAX_RETRY_AFTER_SECONDS = 120.0
SLOW_SECONDS = 10.0             # an answer slower than this counts as the host struggling


def parse_retry_after(value, now=None):
    """Seconds from a ``Retry-After`` header (delta-seconds or an HTTP date); None if absent/unparseable."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return min(float(value), MAX_RETRY_AFTER_SECONDS)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    now = time.time() if now is None else now
    return max(0.0, min(when.timestamp() - now, MAX_RETRY_AFTER_SECONDS))


class HostPacer:
    def __init__(self, floor_seconds):
        self.floor = float(floor_seconds)
        self._crawl_delay = {}
        self._penalty = {}
        self._last = {}

    def set_crawl_delay(self, host, seconds):
        if seconds and seconds > 0:
            self._crawl_delay[host] = min(float(seconds), MAX_GAP_SECONDS)

    def gap(self, host):
        return max(self.floor, self._crawl_delay.get(host, 0.0), self._penalty.get(host, 0.0))

    def wait_seconds(self, host, now=None):
        """How long to wait before the next request to ``host`` (0 when it may go now)."""
        now = time.monotonic() if now is None else now
        return max(0.0, self._last.get(host, float("-inf")) + self.gap(host) - now)

    def policy_wait_seconds(self, host, now):
        """Remaining wait required by robots alone, excluding adaptive penalties."""
        return max(0.0, self._last.get(host, float("-inf")) + self._crawl_delay.get(host, 0.0) - now)

    def record(self, host, status=None, elapsed=0.0, retry_after=None, now=None):
        """Note an answer (``status`` None = network error) and adapt the gap to that host."""
        self._last[host] = time.monotonic() if now is None else now
        struggling = status is None or status == 429 or status >= 500 or elapsed > SLOW_SECONDS
        if struggling:
            raised = min(self.gap(host) * 2, MAX_GAP_SECONDS)
            if retry_after:
                raised = max(raised, min(retry_after, MAX_RETRY_AFTER_SECONDS))
            if raised > self.floor:
                self._penalty[host] = raised
        elif host in self._penalty:
            halved = self._penalty[host] / 2
            if halved <= max(self.floor, self._crawl_delay.get(host, 0.0)):
                del self._penalty[host]
            else:
                self._penalty[host] = halved
