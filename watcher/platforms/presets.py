"""Platform presets — reusable SiteConfig specs keyed to a detected platform.

A preset is rung 2 of the onboarding ladder: one stored config covers every
agency on that platform. RealHomes (WordPress) is the M3 example.
"""
import copy

from ..models import Platform

# WordPress + RealHomes (classic). Sale catalog at /venta/ is a single
# server-rendered page; every minimal field is on the .property-item card.
_REALHOMES_SALE = {
    "source_type": "selectors",
    "enumeration": {
        "mode": "index_pages",
        "index_urls": ["/venta/"],
        "operation": "sale",
        "pagination": {"type": "none"},
    },
    "card_selector": "article.property-item",
    "skip_types": ["emprendimiento"],
    "fields": {
        # Stable WordPress post id from the card's "post-{N}" class (not the slug).
        "publication_id": {"source": "card_attr", "attr": "class", "regex": r"post-(\d+)"},
        "canonical_url": {"source": "selector_attr", "selector": "h4 a", "attr": "href", "absolute_url": True},
        # "Venta - U$S" / "Alquiler $" -> operation + currency from one label.
        "operation": {"source": "selector_text", "selector": "figcaption", "transform": "operation"},
        "currency": {"source": "selector_text", "selector": "figcaption", "transform": "currency"},
        # "320.000 - Casa, PH": price (dot=thousands), type after the dash (compound).
        "price": {"source": "selector_text", "selector": "h5.price", "transform": "price_amount"},
        "property_type": {"source": "selector_text", "selector": "h5.price small", "transform": "type_after_dash"},
        # Neighborhood from the property-city-* taxonomy class (skips capital-federal).
        "neighborhood": {"source": "card_attr", "attr": "class", "transform": "neighborhood_from_classes"},
        "address_block": {"source": "const", "value": ""},  # not on the catalog card
        "surface_m2": {"source": "selector_text", "selector": "span.property-meta-size", "transform": "m2"},
        "surface_kind": {"source": "const", "value": "total"},
        "rooms": {"source": "selector_text", "selector": "span.property-meta-bedrooms", "transform": "first_int"},
    },
    # RealHomes cards omit the street address (a minimal field); recover it from
    # the detail page's <address> element. Tokko/Pixel cards are complete and use
    # dedicated adapters, so they never detail-fetch.
    "detail_fetch": {
        "enabled": True,
        "only_if_missing": ["address_block"],
        "fields": {
            "address_block": {
                "source": "selector_text",
                "selector": "address.title",
                "transform": "realhomes_address",
            },
        },
    },
}

_PRESETS = {Platform.REALHOMES: _REALHOMES_SALE}


def preset_for(platform):
    """Return a deep copy of the preset spec for a platform, or None."""
    spec = _PRESETS.get(platform)
    return copy.deepcopy(spec) if spec else None
