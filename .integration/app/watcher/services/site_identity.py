"""Is this URL a site we already watch? (Issue #128)

The same agency shows up as ``https://x.com.ar``, ``https://www.x.com.ar`` or ``http://X.com.ar/``
depending on who added it (the public roster strips ``www.``, a human pastes whatever the browser
shows). Comparing the raw strings let ``add_sites_batch`` store one agency twice: 217 duplicated
listings and 289 duplicate flags. Identity is the lower-cased host without ``www.`` plus the path
without its trailing slash; the scheme does not matter.
"""
from urllib.parse import urlsplit

from ..models import Site


def site_key(url):
    """Normalised identity of a site URL ('' when there is no host)."""
    parts = urlsplit((url or "").strip())
    host = (parts.netloc or "").lower().removeprefix("www.")
    return f"{host}{parts.path.rstrip('/')}" if host else ""


def find_existing_site(url):
    """The stored Site this URL refers to, or None."""
    key = site_key(url)
    if not key:
        return None
    return next((s for s in Site.objects.order_by("id") if site_key(s.base_url) == key), None)
