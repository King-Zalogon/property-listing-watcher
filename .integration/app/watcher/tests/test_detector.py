"""Platform auto-classification from page markers."""
from watcher.models import Platform
from watcher.platforms.detector import detect_platform

from .conftest import fixture


def test_detects_tokko():
    assert detect_platform(fixture("venta_page1.html")) == Platform.TOKKO


def test_detects_pixel():
    assert detect_platform(fixture("mandia_sale_p1.html")) == Platform.PIXEL


def test_unknown_is_other():
    assert detect_platform("<html><body>nothing</body></html>") == Platform.OTHER
