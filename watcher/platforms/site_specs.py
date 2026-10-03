"""Hand-authored SiteConfig specs for one-off custom-built sites.

Unlike ``presets.py`` (reusable across every agency on a shared platform),
these specs are each specific to a single agency's bespoke site — the
equivalent of what wrapper induction or hand-authoring would produce, written
directly from a live reconnaissance pass rather than the automated rung-3/4
tools. Keyed by hostname (no scheme, no "www."); ``SiteConfig.selector_origin``
should be ``MANUAL`` for all of these.
"""
import copy

from ..models import Platform
from .presets import preset_for

# Guimat Propiedades: villa-urquiza-only view needs the sidebar location
# filter's query param (?flo[]=24753); the bare /venta path alone renders a
# single featured listing, not a grid. No pagination observed (59 VU listings
# all render on the one filtered page).
_GUIMAT = {
    "source_type": "selectors",
    "enumeration": {
        "mode": "index_pages",
        "index_urls": ["/venta?flo%5B%5D=24753"],
        "operation": "sale",
        "pagination": {"type": "none"},
    },
    "card_selector": "div.ficha-top-margin",
    "fields": {
        "publication_id": {
            "source": "selector_attr", "selector": "div.propiedad_address a", "attr": "href",
            "regex": r"/propiedad/ver/(\d+)",
        },
        "canonical_url": {
            "source": "selector_attr", "selector": "div.propiedad_address a", "attr": "href",
            "absolute_url": True,
        },
        "property_type": {
            "source": "selector_text", "selector": "div.propiedad_address h3",
            "regex": r"^(.+?)\s+EN\s+", "transform": "deslug",
        },
        "neighborhood": {
            "source": "selector_text", "selector": "div.propiedad_address h3",
            "regex": r"EN\s+(.+?)\s*\|", "transform": "deslug_neighborhood",
        },
        "address_block": {
            "source": "selector_text", "selector": "div.propiedad_address h3",
            "regex": r"\|\s*(.+)$",
        },
        # Two visually-identical badge <div>s share the same class (property
        # type badge vs. price badge) -- only the whole card's text plus a
        # "PRECIO" anchor disambiguates which is which.
        # Guimat prices are comma-thousands ("U$S 132,000"), not the AR dot-thousands
        # convention -- price_amount_intl, not price_amount.
        "price": {"source": "card_text", "regex": r"PRECIO\s+(U\$S\s*[\d.,]+)", "transform": "price_amount_intl"},
        "currency": {"source": "card_text", "regex": r"PRECIO\s+(U\$S\s*[\d.,]+)", "transform": "currency"},
        "surface_m2": {"source": "card_text", "regex": r"Sup Cubierta\s+([\d.,]+)", "transform": "m2"},
        "surface_kind": {"source": "const", "value": "covered"},
        "rooms": {"source": "card_text", "regex": r"Dormitorios\s+(\d+)", "transform": "first_int"},
    },
    "notes": (
        "Villa Urquiza filter requires ?flo[]=24753 on /venta (form is JS/GET, "
        "no server-side pagination observed for this filtered subset). Prices "
        "are comma-thousands, not the AR dot-thousands convention."
    ),
}

# Vega Vende (Estudio Podio): single page, ~15 listings, no pagination. Surface
# area is absent from the index card entirely -- recovered via detail-fetch
# from the "Superficie cubierta/total" lines under #caracteristicas.
_VEGA_VENDE = {
    "source_type": "selectors",
    "enumeration": {
        "mode": "index_pages",
        "index_urls": ["/propiedades/compra"],
        "operation": "sale",
        "pagination": {"type": "none"},
    },
    "card_selector": 'a[href*="/propiedad/"]',
    "fields": {
        "publication_id": {"source": "card_attr", "attr": "href", "regex": r"/propiedad/(\d+)"},
        "canonical_url": {"source": "card_attr", "attr": "href", "absolute_url": True},
        "operation": {"source": "selector_text", "selector": ".custom_font_pill_card", "transform": "operation"},
        "neighborhood": {
            "source": "selector_text",
            "selector": ".custom_card_subtitle_full_width_2",
            "transform": "deslug_neighborhood",
        },
        "address_block": {"source": "selector_text", "selector": "h5.card-title"},
        "property_type": {
            "source": "selector_text", "selector": ".custom_card_subtitle_full_width",
            "regex": r"^([^\d]+)", "transform": "strip",
        },
        "rooms": {
            "source": "selector_text", "selector": ".custom_card_subtitle_full_width",
            "regex": r"(\d+)\s*Dormitorios", "transform": "first_int",
        },
        # Vega Vende prices are also comma-thousands ("U$S 189,000") -- price_amount_intl.
        "price": {"source": "selector_text", "selector": ".custom_card_price_2", "transform": "price_amount_intl"},
        "currency": {"source": "selector_text", "selector": ".custom_card_price_2", "transform": "currency"},
    },
    "detail_fetch": {
        "enabled": True,
        "only_if_missing": ["covered_m2"],
        "fields": {
            "covered_m2": {
                "source": "selector_text", "selector": "#caracteristicas",
                "regex": r"Superficie cubierta:\s*([\d.,]+)", "transform": "m2",
            },
            "total_m2": {
                "source": "selector_text", "selector": "#caracteristicas",
                "regex": r"Superficie total:\s*([\d.,]+)", "transform": "m2",
            },
        },
    },
}

# Migliorisi Propiedades: ~780 sale listings, path-segment pagination
# (/departamentos/2, not /page/2/ or ?page=2). Only the "departamentos" index
# is confirmed live; other property-type index URLs (casas, ph, locales...)
# exist in nav but weren't confirmed during recon -- add once verified, rather
# than guessing slugs that could 404 and read as a parse anomaly.
# Surface area is detail-page-only; detail-fetch is deliberately left OFF here
# given the volume (~780 listings x a detail fetch each would be a very long,
# heavy crawl) -- the same tradeoff Tokko/Pixel's dedicated adapters make.
_MIGLIORISI = {
    "source_type": "selectors",
    "enumeration": {
        "mode": "index_pages",
        "index_urls": ["/listado-de-propiedades/venta/departamentos/"],
        "operation": "sale",
        "pagination": {"type": "page_path", "pattern": "{n}"},
    },
    "card_selector": "a.item.housing",
    "fields": {
        "publication_id": {"source": "card_attr", "attr": "href", "regex": r"/propiedad/ver/(a\d+)"},
        "canonical_url": {"source": "card_attr", "attr": "href", "absolute_url": True},
        "address_block": {"source": "selector_text", "selector": "h2.adr", "regex": r"^(.+?)\.\s"},
        "property_type": {
            "source": "selector_text", "selector": "h2.adr",
            "regex": r"\.\s*(.+?)\s+de\s+\d+\s+ambientes", "transform": "strip",
        },
        "rooms": {
            "source": "selector_text",
            "selector": "h2.adr",
            "regex": r"de\s+(\d+)\s+ambientes",
            "transform": "first_int",
        },
        "neighborhood": {
            "source": "selector_text", "selector": "h2.adr",
            "regex": r"en\s+(?:Venta|Alquiler)\s+en\s+(.+)$", "transform": "strip",
        },
        "price": {"source": "selector_text", "selector": "p.price", "transform": "price_amount"},
        "currency": {"source": "selector_text", "selector": "p.price", "transform": "currency"},
    },
    "notes": (
        "Only /listado-de-propiedades/venta/departamentos/ confirmed; add other "
        "property-type index URLs once their slugs are verified. Detail-fetch "
        "for surface area deliberately left off given ~780-listing volume."
    ),
}

# Matias Marcolini: WordPress, custom theme (not RealHomes) -- confirmed a
# mismatch, so this is its own generic-adapter config rather than forcing the
# RealHomes preset. Standard WP path pagination (/inmuebles/page/{n}/).
_MARCOLINI = {
    "source_type": "selectors",
    "enumeration": {
        "mode": "index_pages",
        "index_urls": ["/inmuebles/"],
        # /inmuebles/ mixes sale and rent; each card's own "operation" field
        # (below) determines its type, not this enumeration default.
        "operation": "",
        "pagination": {"type": "page_path"},  # default pattern "page/{n}/" matches
    },
    "card_selector": "div.card.h-100.position-relative",
    "fields": {
        "publication_id": {
            "source": "selector_text", "selector": "small.text-muted",
            "regex": r"C[oó]digo:\s*#(\S+)",
        },
        "canonical_url": {
            "source": "selector_attr",
            "selector": "h3.card-title a",
            "attr": "href",
            "absolute_url": True,
        },
        "operation": {
            "source": "selector_attr", "selector": "h3.card-title a", "attr": "href",
            "regex": r"-(alquiler|venta)-", "transform": "operation",
        },
        "property_type": {
            "source": "selector_text",
            "selector": "h3.card-title a",
            "regex": r"^(.+?)\s+en\s+",
            "transform": "strip",
        },
        "neighborhood": {
            "source": "selector_text", "selector": "h3.card-title a",
            "regex": r"\s+en\s+(.+)$", "transform": "deslug_neighborhood",
        },
        "address_block": {"source": "selector_text", "selector": "span.property-address", "regex": r"^([^,]+)"},
        "price": {"source": "selector_text", "selector": "span.precio", "transform": "price_amount"},
        "currency": {"source": "selector_text", "selector": "span.precio", "transform": "currency_word"},
        "rooms": {
            "source": "selector_text",
            "selector": "div.caracteristicas span",
            "regex": r"(\d+)\s*amb",
            "transform": "first_int",
        },
    },
    "notes": (
        "RealHomes preset does not apply (custom theme, verified mismatch on "
        "every selector). This site's operation filter is inferred from the "
        "detail URL slug, not the /venta vs /alquiler index, since /inmuebles/ "
        "lists both. Surface area is detail-page-only and not yet enriched here."
    ),
}

# Horanis: same Houzez theme as Curcio, but its sale-status taxonomy term is
# slugged differently per-install ("/estado/en-venta/", not "/status/ventas/").
# Card markup otherwise matches the shared Houzez preset (verified live).
_HORANIS = preset_for(Platform.HOUZEZ)
_HORANIS["enumeration"]["index_urls"] = ["/estado/en-venta/"]
_HORANIS["notes"] = (
    "Same Houzez theme as Curcio/Lopez Magnolio, but this install's sale "
    "taxonomy term slug is /estado/en-venta/, not /status/ventas/."
)

# Raul Pita (Issue #29): Houzez child theme, but a different card variant from
# the shared Houzez preset (price is a comma-thousands "U$D178,000" inside
# span.price; surface/rooms are "65 <icon>m2" with no hz-figure span; the
# neighborhood is only the last en-dash segment of the title). The sale page is
# a single server-rendered grid (6 cards, no pagination links).
_RAULPITA = {
    "source_type": "selectors",
    "enumeration": {
        "mode": "index_pages",
        "index_urls": ["/venta/"],
        "operation": "sale",
        "pagination": {"type": "none"},
    },
    "card_selector": "div.item-listing-wrap[data-hz-id]",
    "fields": {
        "publication_id": {"source": "card_attr", "attr": "data-hz-id"},
        "canonical_url": {
            "source": "selector_attr", "selector": "h2.item-title a", "attr": "href",
            "absolute_url": True,
        },
        "property_type": {"source": "selector_text", "selector": "li.h-type span"},
        "neighborhood": {
            "source": "selector_text", "selector": "h2.item-title a",
            "regex": r"–\s*([^–]+?)\s*$", "transform": "strip",
        },
        "address_block": {"source": "selector_text", "selector": "address.item-address"},
        "price": {"source": "selector_text", "selector": "span.price", "transform": "price_amount_intl"},
        "currency": {"source": "selector_text", "selector": "span.price", "transform": "currency"},
        "surface_m2": {"source": "selector_text", "selector": "li.h-area", "transform": "m2"},
        "surface_kind": {"source": "const", "value": "total"},
        "rooms": {"source": "selector_text", "selector": "li.h-beds", "transform": "first_int"},
    },
    "notes": (
        "Houzez child theme with its own card variant (not the shared Houzez preset). "
        "Prices are comma-thousands USD (U$D178,000). Office listings share the grid. "
        "Single page of ~6 cards, no pagination."
    ),
}

SITE_SPECS = {
    "guimatpropiedades.com.ar": _GUIMAT,
    "vegavende.com": _VEGA_VENDE,
    "migliorisi.com.ar": _MIGLIORISI,
    "marcoliniprop.com": _MARCOLINI,
    "horanis.ar": _HORANIS,
    "raulpita.com": _RAULPITA,
}


def spec_for_host(host):
    """Return a deep copy of the hand-authored spec for a hostname, or None."""
    spec = SITE_SPECS.get((host or "").lower().removeprefix("www."))
    return copy.deepcopy(spec) if spec else None
