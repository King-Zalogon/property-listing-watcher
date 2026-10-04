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

# Mapaprop: a custom multi-tenant real-estate platform (many independent agency
# sites share the same template, e.g. quercia.com.ar). One card per tenant is
# `div.searchpage-item id="{numeric_id}"` -> a stable, non-slug publication id.
# Surface area is prose in the title/description, not a dedicated field, so
# ``surface_m2`` is best-effort and often comes back empty (never fabricated).
_MAPAPROP_SALE = {
    "source_type": "selectors",
    "enumeration": {
        "mode": "index_pages",
        # Mapaprop's own links use an explicit page=0 for the first page; later
        # pages append a second "page=" query param (last-wins server-side).
        "index_urls": ["/buscar/?type=&operation=1&page=0"],
        "operation": "sale",
        "pagination": {"type": "query", "param": "page"},
    },
    "card_selector": "div.searchpage-item",
    "fields": {
        "publication_id": {"source": "card_attr", "attr": "id"},
        "canonical_url": {"source": "selector_attr", "selector": "div.title a", "attr": "href", "absolute_url": True},
        "property_type": {
            "source": "selector_attr", "selector": "div.title a", "attr": "href",
            "regex": r"-de-(.+?)-en-", "transform": "deslug",
        },
        "neighborhood": {
            "source": "selector_attr", "selector": "div.title a", "attr": "href",
            "regex": r"-en-(.+?)-capital-federal-", "transform": "deslug_neighborhood",
        },
        "address_block": {"source": "selector_text", "selector": "div.description strong"},
        "rooms": {
            "source": "selector_text", "selector": "div.description",
            "regex": r"Dormitorios:\s*(\d+)", "transform": "first_int",
        },
        "price": {"source": "selector_text", "selector": "div.price", "transform": "price_amount"},
        "currency": {"source": "selector_text", "selector": "div.price", "transform": "currency"},
        "surface_m2": {
            "source": "selector_text", "selector": "div.title",
            "regex": r"(\d+(?:[.,]\d+)?)\s*[Mm][²2]", "transform": "m2",
        },
        "surface_kind": {"source": "const", "value": "total"},
    },
}

# Houzez (WordPress): a different, very widely-used real-estate theme from
# RealHomes -- 3 of the batch's expected "RealHomes" agencies (Curcio, Horanis,
# Lopez Magnolio) turned out to run this instead, discovered via a live
# dry-run (detect_platform only fingerprints "themes/realhomes" specifically).
# Card is `div.item-listing-wrap[data-hz-id]`, a stable numeric id Houzez sets
# itself. Sale archive is a per-status path; pagination matches the generic
# WordPress default ("page/{n}/").
_HOUZEZ_SALE = {
    "source_type": "selectors",
    "enumeration": {
        "mode": "index_pages",
        "index_urls": ["/status/ventas/"],
        "operation": "sale",
        "pagination": {"type": "page_path"},  # default pattern "page/{n}/" matches
    },
    "card_selector": "div.item-listing-wrap[data-hz-id]",
    "fields": {
        "publication_id": {"source": "card_attr", "attr": "data-hz-id"},
        "canonical_url": {
            "source": "selector_attr",
            "selector": "h2.item-title a",
            "attr": "href",
            "absolute_url": True,
        },
        "operation": {"source": "selector_text", "selector": "a.label-status", "transform": "operation"},
        "property_type": {"source": "selector_text", "selector": "li.h-type span"},
        "neighborhood": {
            # Greedy ".*" backtracks to the LAST "en " in the title (titles can
            # read "... en venta en Nunez" -- the operation word also says "en").
            "source": "selector_text", "selector": "h2.item-title a",
            "regex": r".*\ben\s+([^,]+?)(?:,\s*(?:CABA|Capital Federal))?\.?\s*$",
            "transform": "strip",
        },
        # Not every Houzez install wraps the address in a <span> -- select the
        # <address> element itself so .text() picks up either shape.
        "address_block": {"source": "selector_text", "selector": "address.item-address"},
        # Some installs use li.item-price-text, others just li.item-price.
        "price": {"source": "selector_text", "selector": "li.item-price", "transform": "price_amount"},
        "currency": {"source": "selector_text", "selector": "li.item-price", "transform": "currency"},
        "surface_m2": {"source": "selector_text", "selector": "li.h-area span.hz-figure", "transform": "m2"},
        "surface_kind": {"source": "const", "value": "total"},
        "rooms": {"source": "selector_text", "selector": "li.h-beds span.hz-figure", "transform": "first_int"},
    },
}

_PRESETS = {
    Platform.REALHOMES: _REALHOMES_SALE,
    Platform.HOUZEZ: _HOUZEZ_SALE,
    "mapaprop": _MAPAPROP_SALE,
}


def preset_for(platform):
    """Return a deep copy of the preset spec for a platform (or custom preset
    key, e.g. "mapaprop"), or None."""
    spec = _PRESETS.get(platform)
    return copy.deepcopy(spec) if spec else None
