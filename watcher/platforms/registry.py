"""Single adapter-dispatch rule, shared by ingest, add_site, and add_sites_batch.

Previously this if/elif lived duplicated in ``services/ingest.py`` and
``management/commands/add_site.py``; both now delegate here so a new adapter
or dispatch rule is written once.
"""
from ..models import Platform
from .generic import GenericConfigAdapter
from .pixel import PixelAdapter
from .tokko import TokkoAdapter
from .xintel import XintelAdapter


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
    return None
