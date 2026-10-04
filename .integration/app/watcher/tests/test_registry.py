"""Regression: the unified resolve_adapter() dispatch behaves exactly like the
two if/elif blocks it replaced in ingest.py and add_site.py."""
from types import SimpleNamespace

import pytest

from watcher.models import Platform, Site, SiteConfig
from watcher.platforms.generic import GenericConfigAdapter
from watcher.platforms.pixel import PixelAdapter
from watcher.platforms.presets import preset_for
from watcher.platforms.registry import (
    platform_for_spec,
    resolve_adapter,
    resolve_onboarding_spec,
)
from watcher.platforms.tokko import TokkoAdapter
from watcher.services.ingest import build_adapter

BASE_URL = "https://example.com"


def test_tokko_platform_resolves_dedicated_adapter():
    site = SimpleNamespace(base_url=BASE_URL, platform=Platform.TOKKO)
    adapter = resolve_adapter(site, client=None)
    assert isinstance(adapter, TokkoAdapter)


def test_pixel_platform_resolves_dedicated_adapter():
    site = SimpleNamespace(base_url=BASE_URL, platform=Platform.PIXEL, site_config={"user_id": "1"})
    adapter = resolve_adapter(site, client=None)
    assert isinstance(adapter, PixelAdapter)


def test_spec_override_always_wins():
    # Even a Tokko-platform site should dry-run a proposed spec when one is given.
    site = SimpleNamespace(base_url=BASE_URL, platform=Platform.TOKKO)
    adapter = resolve_adapter(site, client=None, spec=preset_for(Platform.REALHOMES))
    assert isinstance(adapter, GenericConfigAdapter)


def test_reviewed_host_spec_precedes_platform_fingerprint():
    site = SimpleNamespace(base_url="https://www.guimatpropiedades.com.ar/", platform=Platform.TOKKO)
    spec, origin = resolve_onboarding_spec(site, Platform.TOKKO)
    assert spec["enumeration"]["index_urls"] == ["/venta?flo%5B%5D=24753"]
    assert origin == SiteConfig.Origin.MANUAL
    assert platform_for_spec(Platform.TOKKO, origin) == Platform.OTHER
    assert platform_for_spec(Platform.XINTEL, origin) == Platform.OTHER


def test_platform_hint_resolves_a_preset_for_unknown_candidate():
    site = SimpleNamespace(base_url="https://example.com", platform=Platform.OTHER)
    spec, origin = resolve_onboarding_spec(site, Platform.OTHER, "realhomes")
    assert spec == preset_for(Platform.REALHOMES)
    assert origin == SiteConfig.Origin.PRESET


def test_config_driven_site_without_spec_uses_generic_adapter():
    site = SimpleNamespace(base_url=BASE_URL, platform=Platform.OTHER, config=object())
    adapter = resolve_adapter(site, client=None)
    assert isinstance(adapter, GenericConfigAdapter)


def test_no_adapter_resolvable_returns_none():
    site = SimpleNamespace(base_url=BASE_URL, platform=Platform.OTHER, config=None)
    assert resolve_adapter(site, client=None) is None


@pytest.mark.django_db
def test_ingest_build_adapter_raises_when_unresolvable():
    site = Site.objects.create(name="X", base_url=BASE_URL, platform=Platform.OTHER)
    with pytest.raises(NotImplementedError):
        build_adapter(site, client=None)


@pytest.mark.django_db
def test_ingest_build_adapter_uses_generic_when_config_present():
    site = Site.objects.create(name="X", base_url=BASE_URL, platform=Platform.OTHER)
    SiteConfig.objects.create(site=site, spec=preset_for(Platform.REALHOMES))
    site.refresh_from_db()
    adapter = build_adapter(site, client=None)
    assert isinstance(adapter, GenericConfigAdapter)


@pytest.mark.django_db
def test_ingest_build_adapter_tokko_and_pixel_unaffected():
    tokko_site = Site.objects.create(name="T", base_url=BASE_URL, platform=Platform.TOKKO)
    assert isinstance(build_adapter(tokko_site, client=None), TokkoAdapter)

    pixel_site = Site.objects.create(
        name="P", base_url=BASE_URL, platform=Platform.PIXEL, site_config={"user_id": "1"}
    )
    assert isinstance(build_adapter(pixel_site, client=None), PixelAdapter)
