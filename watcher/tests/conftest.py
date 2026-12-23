import pathlib
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.utils import timezone

from watcher.models import Currency, Listing, Observation, Operation, Platform, SearchCriteria, Site

FIXTURES = pathlib.Path(__file__).parent / "fixtures"
BASE_URL = "https://www.hakimprop.com.ar"


def fixture(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


class FakeResponse:
    def __init__(self, text, status_code=200):
        self.text = text
        self.status_code = status_code


class FakeClient:
    """Stand-in for SiteClient: maps full URLs to fixture bodies (no network)."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url):
        self.calls.append(url)
        value = self.routes.get(url)
        if value is None:
            return FakeResponse("", status_code=404)
        if isinstance(value, FakeResponse):
            return value
        return FakeResponse(value)


@pytest.fixture
def fake_site():
    """Lightweight site for pure-parser tests (no DB)."""
    return SimpleNamespace(base_url=BASE_URL)


def routes(**pages):
    """Build a URL->body map for the Tokko crawl walk."""
    return pages


@pytest.fixture
def match_world(db):
    SearchCriteria.objects.create(
        name="vu", enabled=True, neighborhoods=["Villa Urquiza"],
        operation_type=Operation.SALE, price_currency=Currency.USD,
        price_min=Decimal("45000"), price_max=Decimal("80000"), m2_min=Decimal("35"),
    )
    site = Site.objects.create(name="Hakim", base_url="https://x", platform=Platform.TOKKO)
    listing = Listing.objects.create(
        site=site, publication_id="9", canonical_url="https://x/p/9-depto",
        operation_type=Operation.SALE, property_type="Departamento",
        neighborhood="Villa Urquiza", address_block="Calle Falsa 123",
        first_seen=timezone.now() - timedelta(days=5),
    )
    Observation.objects.create(
        listing=listing, native_price=Decimal("60000"),
        native_currency=Currency.USD, total_m2=Decimal("47"), surface_kind="total",
    )
    return listing


@pytest.fixture(autouse=True)
def _no_geocoding_in_cycle(settings, tmp_path):
    """cycle geocodes new addresses and refills the FX history and the UVA index live (Issues #224, #244, #237), and retrains
    the valuation (#233), backs up the database (#372) and checks roster sites (#423): never from a test; their own tests opt in."""
    settings.WATCHER = {**settings.WATCHER, "GEOCODE_PER_CYCLE": 0, "FX_BACKFILL_EVERY_DAYS": 0, "UVA_EVERY_DAYS": 0,
                        "BACKUP_EVERY_DAYS": 0, "BACKUP_DIR": str(tmp_path / "backups"),
                        "VALUATION_EVERY_DAYS": 0, "MARKET_INDEX_EVERY_DAYS": 0, "ROSTER_SWEEP_PER_CYCLE": 0,
                        "SNAPSHOT_DIR": str(tmp_path / "snapshots")}      # crawl snapshots (Issue #223) never land in the repo


PROXY_VARS = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy")


class NetworkBlocked(RuntimeError):
    """A test tried to reach a host that is not this machine (Issue #382)."""


def _is_loopback(address):
    import ipaddress

    host = address[0] if isinstance(address, tuple) else address
    if host in ("localhost", ""):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """The suite runs offline (Issue #382): every outbound connection that is not loopback fails at once and names
    its host. The local Supabase emulator, PostgREST and Chromium stay reachable. The proxy variables are cleared too,
    so a stray call cannot slip out through a local proxy. A test that needs a real site stubs it instead."""
    import socket

    for name in PROXY_VARS:
        monkeypatch.delenv(name, raising=False)
    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex

    blocked = []

    def guard(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6) and not _is_loopback(address):
            blocked.append(f"{address[0]}:{address[1]}")
            raise NetworkBlocked(f"a test tried to reach {address[0]}:{address[1]}; stub the call instead")

    def connect(sock, address):
        guard(sock, address)
        return real_connect(sock, address)

    def connect_ex(sock, address):
        guard(sock, address)
        return real_connect_ex(sock, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    yield blocked
    # Code under test may catch the error and fall back (a stale FX rate, say): the attempt still fails the test.
    # A test that checks the guard itself clears the list.
    if blocked:
        pytest.fail(f"the test tried to reach the internet: {', '.join(blocked)}", pytrace=False)


@pytest.fixture(autouse=True)
def _no_cloud_retry_wait(monkeypatch):
    """The cloud client retries a dropped connection after a few seconds (Issue #365): no waiting in tests."""
    monkeypatch.setattr("watcher.cloud.client.RETRY_DELAYS", (0, 0, 0))


@pytest.fixture(autouse=True)
def _isolated_crawl_lock(tmp_path, monkeypatch):
    """Never touch the real crawl.lock from tests (Issue #58)."""
    monkeypatch.setenv("PW_CRAWL_LOCK", str(tmp_path / "crawl.lock"))
