import pathlib
from types import SimpleNamespace

import pytest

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
