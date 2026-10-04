"""Persistence helpers for the reviewed scraper config attached to a Site."""
from ..models import SiteConfig


def store_site_config(site, spec, origin=None, notes=None):
    """Create or replace the site's persisted adapter spec.

    SiteConfig is one-to-one with Site. Upserting lets a newly reviewed spec
    replace stale selectors without leaving duplicate configs or raising an
    integrity error. ``site`` must already have been saved.
    """
    if spec is None:
        return None
    if origin is None:
        origin = (SiteConfig.Origin.INDUCED if spec.get("synthesized")
                  else SiteConfig.Origin.PRESET)
    defaults = {
        "source_type": spec.get("source_type", SiteConfig.SourceType.SELECTORS),
        "selector_origin": origin,
        "spec": spec,
        "notes": spec.get("notes", "") if notes is None else notes,
    }
    config, _ = SiteConfig.objects.update_or_create(site=site, defaults=defaults)
    return config
