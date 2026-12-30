"""Adapter dispatch and shared onboarding-spec resolution.

Previously this if/elif lived duplicated in ``services/ingest.py`` and
``management/commands/add_site.py``; both now delegate here so a new adapter
or dispatch rule is written once. Onboarding also resolves the reviewed,
per-host seed spec before falling back to reusable platform presets.
"""
from urllib.parse import urlsplit

from ..models import Platform, SiteConfig
from .generic import GenericConfigAdapter
from .lobo import BASE as LOBO_BASE
from .lobo import LoboAdapter
from .pixel import PixelAdapter
from .presets import preset_for
from .site_specs import spec_for_host
from .tokko import TokkoAdapter
from .xintel import XintelAdapter


def resolve_onboarding_spec(site, platform=None, platform_hint=None):
    """Return ``(spec, origin)`` for an onboarding candidate.

    A reviewed per-host spec is more specific than a platform fingerprint or
    preset and therefore wins. If there is no hand-reviewed spec, use the
    detected platform preset (or a supplied hint for an otherwise unknown
    platform). Dedicated Tokko/Pixel/Xintel adapters do not need a preset.
    """
    host = (urlsplit(site.base_url or "").hostname or "").lower().removeprefix("www.")
    spec = spec_for_host(host)
    if spec is not None:
        return spec, SiteConfig.Origin.MANUAL

    platform = platform or site.platform
    if platform in (Platform.TOKKO, Platform.PIXEL, Platform.XINTEL):
        return None, None
    spec = preset_for(platform)
    if spec is None and platform == Platform.OTHER and platform_hint:
        spec = preset_for(platform_hint)
    if spec is None:
        return None, None
    origin = (SiteConfig.Origin.INDUCED if spec.get("synthesized")
              else SiteConfig.Origin.PRESET)
    return spec, origin


def platform_for_spec(platform, origin):
    """Keep manual specs on the config-driven adapter path after saving."""
    if origin == SiteConfig.Origin.MANUAL and platform in (
        Platform.TOKKO, Platform.PIXEL, Platform.XINTEL,
    ):
        return Platform.OTHER
    return platform


def resolve_adapter(site, client, spec=None):
    """Pick the adapter for ``site``.

    ``spec`` (a SiteConfig.spec dict), when given, always wins — it lets
    onboarding dry-run a proposed config before anything is persisted.
    Returns ``None`` when no adapter can be resolved (unsupported platform,
    no spec, no SiteConfig on a config-driven site).
    """
    if spec is not None:
        return GenericConfigAdapter(site, client, spec=spec)
    if site.platform == Platform.TOKKO:
        return TokkoAdapter(site, client)
    if site.platform == Platform.PIXEL:
        return PixelAdapter(site, client)
    if site.platform == Platform.XINTEL:
        return XintelAdapter(site, client)
    if getattr(site, "config", None) is not None:
        return GenericConfigAdapter(site, client)
    if site.base_url.rstrip("/") == LOBO_BASE:
        return LoboAdapter(site, client)
    return None
