import pytest

from watcher.models import Platform, Site, SiteConfig
from watcher.platforms.presets import preset_for
from watcher.services.site_config import store_site_config


@pytest.mark.django_db
def test_store_site_config_replaces_the_existing_one_to_one_row():
    site = Site.objects.create(name="Example", base_url="https://example.com", platform=Platform.OTHER)
    original = store_site_config(site, {"source_type": "selectors", "fields": {"price": "old"}},
                                 SiteConfig.Origin.MANUAL)

    replacement_spec = preset_for(Platform.REALHOMES)
    replacement = store_site_config(site, replacement_spec, SiteConfig.Origin.PRESET)

    assert replacement.pk == original.pk
    assert SiteConfig.objects.filter(site=site).count() == 1
    replacement.refresh_from_db()
    assert replacement.spec == replacement_spec
    assert replacement.selector_origin == SiteConfig.Origin.PRESET
    assert replacement.source_type == SiteConfig.SourceType.SELECTORS
