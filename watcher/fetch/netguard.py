"""Which URLs the crawler may fetch (Issue #161).

People can submit agency sites, and the laptop (or a hosted runner) fetches them, so a submission must
never be able to point the crawler at its own network: ``localhost``, the router, a printer, a cloud
metadata service (169.254.169.254). ``blocked_reason`` is the one check: it returns why a URL is refused,
or None. The Fetcher built by ``build_fetcher`` applies it to every request and every redirect hop.

Known limit: the name is resolved here and again by the HTTP client when it connects, so a hostile DNS
server could answer differently the second time (DNS rebinding). Pinning the connection to the checked
address would close it; see docs/MULTI_USER.md.
"""
import ipaddress
import socket
from urllib.parse import urlsplit

ALLOWED_PORTS = {None, 80, 443}
_BLOCKED_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home", ".corp", ".intranet")


class BlockedTarget(Exception):
    """A URL the crawler refuses to fetch (the message says why)."""


def _bad_address(text):
    """True when the address is anything but a public, routable one (loopback, private, link-local,
    CGNAT, unspecified, multicast, reserved, and IPv4-mapped IPv6 of any of those)."""
    ip = ipaddress.ip_address(text.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_unspecified
            or ip.is_loopback or ip.is_link_local or ip.is_private)


def blocked_reason(url, resolve=socket.getaddrinfo):
    """Why ``url`` must not be fetched, or None. An unresolvable name is not refused here (it cannot reach
    anything; the fetch simply fails)."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return "not a valid URL"
    if parts.scheme not in ("http", "https"):
        return "only http and https are allowed"
    if parts.username is not None or parts.password is not None:
        return "credentials in the URL are not allowed"
    if port not in ALLOWED_PORTS:
        return f"port {port} is not allowed (only 80 and 443)"
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        return "no host"
    if host == "localhost" or host.endswith(_BLOCKED_SUFFIXES):
        return "local or internal host name"
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
        if "." not in host:
            return "host name without a dot (an internal name)"
    if literal is not None:
        return "private or local network address" if _bad_address(str(literal)) else None
    try:
        addresses = {info[4][0] for info in resolve(host, None)}
    except OSError:
        return None
    if any(_bad_address(a) for a in addresses):
        return "resolves to a private or local network address"
    return None


def check_url(url, resolve=socket.getaddrinfo):
    """Raise BlockedTarget unless ``url`` may be fetched."""
    reason = blocked_reason(url, resolve)
    if reason:
        raise BlockedTarget(f"{url}: {reason}")
