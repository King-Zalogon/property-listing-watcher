"""Hand-authored SiteConfig specs for one-off custom-built sites.

Unlike ``presets.py`` (reusable across every agency on a shared platform),
these specs are each specific to a single agency's bespoke site — the
equivalent of what wrapper induction or hand-authoring would produce, written
directly from a live reconnaissance pass rather than the automated rung-3/4
tools. Keyed by hostname (no scheme, no "www."); ``SiteConfig.selector_origin``
should be ``MANUAL`` for all of these.
"""
import copy
import re

from ..models import Platform
from ..normalize import KNOWN_NEIGHBORHOODS
from .presets import preset_for

# One regex over every neighborhood name we recognise, longest first so "Villa Urquiza" wins over "Villa".
_KNOWN_NEIGHBORHOOD_RX = "(?i)\\b(" + "|".join(
    re.escape(n) for n in sorted(KNOWN_NEIGHBORHOODS, key=len, reverse=True)
) + ")\\b"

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
# Surface area is detail-page-only ("Superficie Cubierta" / "30 m2" under
# "Información general"). It used to be left off given the volume (~780 listings
# x a fetch each, every crawl). Detail fetches use a bounded refresh cache (later
# runs reuse what was stored) and at most 60 per run, so the backlog fills over a
# few runs inside the site's time budget (owner data, 2026-10-10: 441 units had
# no surface and could not be valued).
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
    "detail_fetch": {
        "enabled": True,
        "only_if_missing": ["covered_m2", "total_m2"],
        "satisfied_by_any": True,
        "max_per_run": 60,
        "fields": {
            "covered_m2": {"source": "card_text", "regex": r"(?i)superficie\s+cubierta\s*:?\s*([\d.,]+)\s*m",
                           "transform": "m2"},
            "total_m2": {"source": "card_text", "regex": r"(?i)superficie\s+total\s*:?\s*([\d.,]+)\s*m",
                         "transform": "m2"},
        },
    },
    "notes": (
        "Only /listado-de-propiedades/venta/departamentos/ confirmed; add other "
        "property-type index URLs once their slugs are verified. Surface from the "
        "detail page, refreshed on expiry, at most 60 requests per run."
    ),
}

# Matias Marcolini (Issue #94): the site was rebuilt as a Laravel + Inertia app, so the old
# WordPress spec (/inmuebles/, page/{n}/) 404s. Inertia server-renders its page props as JSON in
# <script data-page="app" type="application/json">; /resultados-de-busqueda?operacion=venta
# holds a paginated Laravel resource at props.propiedades.data (9 per page, ?page=N, 41 sales).
# Read straight from that JSON, no CSS selectors. Prices are AR dot-thousands ("795.000"),
# surface is "403,00" (comma decimal), "barrio" is "Villa Urquiza, CABA".
_MARCOLINI = {
    "source_type": "structured",
    "enumeration": {
        "mode": "index_pages",
        "index_urls": ["/resultados-de-busqueda?operacion=venta"],
        "operation": "sale",
        "pagination": {"type": "query", "param": "page"},
    },
    "json": {"selector": 'script[data-page="app"]', "path": "props.propiedades.data"},
    "fields": {
        "publication_id": {"source": "json", "key": "href", "regex": r"-(lp\d+)$"},
        "canonical_url": {"source": "json", "key": "href"},
        "operation": {"source": "json", "key": "operacion", "transform": "operation"},
        "property_type": {"source": "json", "key": "tipo", "regex": r"^(\D+?)\s*(?:\d|$)", "transform": "strip"},
        "neighborhood": {"source": "json", "key": "barrio", "transform": "neighborhood"},
        "address_block": {"source": "json", "key": "direccion", "transform": "strip"},
        "price": {"source": "json", "key": "precio", "transform": "price_amount"},
        "currency": {"source": "json", "key": "moneda", "transform": "currency"},
        "surface_m2": {"source": "json", "key": "superficie", "transform": "m2"},
        "surface_kind": {"source": "const", "value": "total"},
        "rooms": {"source": "json", "key": "ambientes", "transform": "first_int"},
    },
    "notes": (
        "Laravel + Inertia: listings are JSON in <script data-page='app'> (props.propiedades.data), "
        "9 per page, ?page=N. Replaces the old WordPress spec, which 404s since the rebuild."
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

# --- Specs found by the onboarding ladder's rung 3b synthesizer (Issue #89) --------------
# Each was proposed by watcher.onboarding.synth from the live catalog page, then reviewed by
# hand against a saved fixture: sale-only enumeration URL, pagination semantics checked with
# one extra GET (page 2 returns different ids), neighborhoods from the card's own location
# element where there is one instead of the synthesizer's keyword list.
_TYPE_RX = (
    r"(?i)\b(Departamento|Depto|Casa|PH|Dúplex|Duplex|Triplex|Monoambiente|Local|Oficina|Terreno"
    r"|Lote|Cochera|Galpón|Quinta|Loft)\b"
)

# Desimone Grillo: ?operacion[]=1 is the site's own "Venta" filter. Pages are zero-based
# (?pageNum_propiedades=0,1,2...), 20 cards each. Prices are "US$ 695.000" (AR dot-thousands).
_DESIMONE = {
    "source_type": "selectors",
    "enumeration": {
        "mode": "index_pages",
        "index_urls": ["/propiedades.php?operacion%5B%5D=1"],
        "operation": "sale",
        "pagination": {"type": "query", "param": "pageNum_propiedades", "first": 0},
    },
    "card_selector": "div.thumbnail > div.caption",
    "fields": {
        "publication_id": {
            "source": "selector_attr", "selector": "a.link-arrow", "attr": "href", "regex": r"id=(\d+)",
        },
        "canonical_url": {
            "source": "selector_attr", "selector": "a.link-arrow", "attr": "href", "absolute_url": True,
        },
        "price": {"source": "selector_text", "selector": "span.precio", "transform": "price_amount"},
        "currency": {"source": "selector_text", "selector": "span.precio", "transform": "currency"},
        "surface_m2": {
            "source": "selector_text", "selector": "ul.detalles-list", "regex": r"mts\.\s*([\d.,]+)",
            "transform": "m2",
        },
        "surface_kind": {"source": "const", "value": "total"},
        "rooms": {
            "source": "selector_text", "selector": "ul.detalles-list", "regex": r"Hab\.\s*(\d+)",
            "transform": "first_int",
        },
        "property_type": {"source": "selector_text", "selector": "div.propTitulo p", "regex": _TYPE_RX},
        "neighborhood": {"source": "selector_text", "selector": "span.titulo", "transform": "neighborhood"},
        "address_block": {"source": "selector_text", "selector": "div.caption > small", "transform": "strip"},
    },
    # Some card titles are free text with no type ("3 amb Primer piso a refaccionar..."); the detail
    # page's heading always names it ("Paternal Departamento ZP-M-57017834 ...", Issue #395).
    "detail_fetch": {
        "enabled": True,
        "only_if_missing": ["property_type"],
        "max_per_run": 60,
        "fields": {"property_type": {"source": "selector_text", "selector": "h1", "transform": "infer_type"}},
    },
    "notes": (
        "Sale filter operacion[]=1; zero-based page param pageNum_propiedades (20 per page). "
        "Cards have no operation text, so the sale-only URL is what keeps rentals out."
    ),
}

# Oppel: ?p=N is a zero-based page counter inside the filter URL (ope=V sale, tipo=All).
_OPPEL = {
    "source_type": "selectors",
    "enumeration": {
        "mode": "index_pages",
        "index_urls": ["/propiedades?p=0&b=All&ope=V&tipo=All&a1=All&m=&hasta=&loc=All&cal=All&cod="],
        "operation": "sale",
        "pagination": {"type": "query", "param": "p", "first": 0},
    },
    "card_selector": "div.row > div.col-sm-6",
    "fields": {
        "publication_id": {
            "source": "selector_attr", "selector": "a", "attr": "href", "regex": r"(\d{3,})(?!.*\d{3,})",
        },
        "canonical_url": {"source": "selector_attr", "selector": "a", "attr": "href", "absolute_url": True},
        "price": {"source": "selector_text", "selector": "h3 span", "transform": "price_amount"},
        "currency": {"source": "selector_text", "selector": "h3 span", "transform": "currency"},
        "surface_m2": {
            "source": "selector_text", "selector": "div.card-image-rating p", "transform": "m2",
            "regex": r"([\d.,]+)\s*m",
        },
        "surface_kind": {"source": "const", "value": "total"},
        "property_type": {"source": "selector_text", "selector": "h2.tipoentit", "regex": _TYPE_RX},
        "neighborhood": {
            "source": "selector_text", "selector": "h4", "regex": r"-\s*([^-]+)$", "transform": "neighborhood",
        },
        "address_block": {"source": "selector_text", "selector": "h4", "transform": "strip"},
    },
    "notes": "Zero-based ?p= counter inside the sale filter URL; 14 cards per page.",
}

# Aranalfe: /propiedades/?operacion[]=1 (sale, all types); pages are
# /propiedades/page/N/?operacion[]=1 (the page segment sits before the query string).
_ARANALFE = {
    "source_type": "selectors",
    "enumeration": {
        "mode": "index_pages",
        "index_urls": ["/propiedades/?operacion%5B%5D=1"],
        "operation": "sale",
        "pagination": {"type": "page_path", "pattern": "page/{n}/"},
    },
    "card_selector": "div.col-xxl-3 > a.card-property",
    "fields": {
        "publication_id": {"source": "card_attr", "attr": "href", "regex": r"(\d{5,})"},
        "canonical_url": {"source": "card_attr", "attr": "href", "absolute_url": True},
        "price": {"source": "selector_text", "selector": "p.amount", "transform": "price_amount"},
        "currency": {"source": "selector_text", "selector": "p.amount", "transform": "currency"},
        "surface_m2": {"source": "selector_text", "selector": "p.total", "transform": "m2"},
        "surface_kind": {"source": "const", "value": "total"},
        "property_type": {"source": "selector_text", "selector": "p.type", "regex": _TYPE_RX},
        "neighborhood": {
            "source": "selector_text", "selector": "p.district", "regex": r",\s*([^,]+)$",
            "transform": "neighborhood",
        },
        "operation": {"source": "selector_text", "selector": "p.type", "transform": "operation"},
        "address_block": {"source": "selector_text", "selector": "p.name", "transform": "strip"},
    },
    "notes": "Sale filter operacion[]=1; WordPress-style /page/N/ before the query string.",
}

# Achaval Cornejo: /propiedades/operacion/venta/ with /page/N/ pagination (about 34 pages).
# Many cards are units in developments: the title doubles as the address, and the card has no
# property-type word.
_ACHAVAL = {
    "source_type": "selectors",
    "enumeration": {
        "mode": "index_pages",
        "index_urls": ["/propiedades/operacion/venta/"],
        "operation": "sale",
        "pagination": {"type": "page_path", "pattern": "page/{n}/"},
    },
    "card_selector": "div.feed-properties > div.item",
    "fields": {
        "publication_id": {
            "source": "selector_attr", "selector": "a", "attr": "href", "regex": r"/propiedad/(\d+)",
        },
        "canonical_url": {"source": "selector_attr", "selector": "a", "attr": "href", "absolute_url": True},
        "price": {"source": "selector_text", "selector": "div.price p", "transform": "price_amount"},
        "currency": {"source": "selector_text", "selector": "div.price p", "transform": "currency"},
        "surface_m2": {"source": "selector_text", "selector": "p.surface", "transform": "m2"},
        "surface_kind": {"source": "const", "value": "total"},
        "neighborhood": {"source": "selector_text", "selector": "p.address", "transform": "neighborhood"},
        "operation": {"source": "selector_text", "selector": "span.operation", "transform": "operation"},
        "address_block": {"source": "selector_text", "selector": "div.title h2", "transform": "strip"},
        # No type on the card, but its hidden Tokko reference code carries it ("AP..." = apartment;
        # owner data, 2026-10-10: 639 units were typeless and so never valued).
        "property_type": {"source": "selector_text", "selector": "p.code", "transform": "tokko_type_code"},
    },
    "notes": "About 34 pages of ~24; mostly development units. Type from the hidden Tokko code.",
}

# Beigel: a single /comprar page with 8 cards, no pagination. Card text reads
# "street number| Neighborhood | blurb".
_BEIGEL = {
    "source_type": "selectors",
    "enumeration": {
        "mode": "index_pages",
        "index_urls": ["/comprar"],
        "operation": "sale",
        "pagination": {"type": "none"},
    },
    "card_selector": "div > a.card",
    "fields": {
        "publication_id": {"source": "card_attr", "attr": "href", "regex": r"(\d{3,})(?!.*\d{3,})"},
        "canonical_url": {"source": "card_attr", "attr": "href", "absolute_url": True},
        "price": {"source": "selector_text", "selector": "h3.card-price", "transform": "price_amount"},
        "currency": {"source": "selector_text", "selector": "h3.card-price", "transform": "currency"},
        "surface_kind": {"source": "const", "value": "total"},
        "rooms": {
            "source": "selector_text", "selector": "h2.card-title", "regex": r"(?i)(\d+)\s*(?:amb|dorm)",
            "transform": "first_int",
        },
        "property_type": {"source": "selector_text", "selector": "h2.card-title", "regex": _TYPE_RX},
        "neighborhood": {
            "source": "selector_text", "selector": "p.card-text", "regex": r"\|\s*([^|]+?)\s*\|",
            "transform": "neighborhood",
        },
        "address_block": {
            "source": "selector_text", "selector": "p.card-text", "regex": r"^([^|]+)", "transform": "strip",
        },
    },
    "notes": "Single page. Price 'u$s 1' on a card means 'consultar', not a real price.",
}

# Inmobiliaria Villanueva (Issue #91): one page with every sale (id_operacion=2), no pagination.
# Prices are comma-thousands ("USD 215,000"); the title reads "Street 123 | Neighborhood".
_VILLANUEVA = {
    "source_type": "selectors",
    "enumeration": {
        "mode": "index_pages",
        "index_urls": ["/propiedades.php?id_operacion=2"],
        "operation": "sale",
        "pagination": {"type": "none"},
    },
    "card_selector": "article.portfolio-item",
    "fields": {
        "publication_id": {"source": "selector_attr", "selector": "a", "attr": "href", "regex": r"/propiedad/(\d+)-"},
        "canonical_url": {"source": "selector_attr", "selector": "a", "attr": "href", "absolute_url": True},
        "price": {"source": "selector_text", "selector": "div.badge-precio", "transform": "price_amount_intl"},
        "currency": {"source": "selector_text", "selector": "div.badge-precio", "transform": "currency"},
        "surface_kind": {"source": "const", "value": "total"},
        "property_type": {"source": "selector_text", "selector": "div.sale-flash", "regex": r"^(.+?)\s*-"},
        "neighborhood": {
            "source": "selector_text", "selector": "h3", "regex": r"\|\s*(.+)$", "transform": "neighborhood",
        },
        "address_block": {
            "source": "selector_text", "selector": "h3", "regex": r"^([^|]+?)\s*\|", "transform": "strip",
        },
    },
    "notes": "Single page of ~30 sales (id_operacion=2). No m2/rooms on the card. Comma-thousands prices.",
}

# Ashardjian (Issue #91): table layout, no card element. Each listing is a <td class="txtbusc">
# holding one a.titbusc ("U$S 390.000  STREET 123, Palermo, Capital Federal, ...") plus a blurb;
# td.txtbusc cells without a link (spacers) have no id and are skipped. One page per category.
_ASHARDJIAN = {
    "source_type": "selectors",
    "enumeration": {
        "mode": "index_pages",
        # ventaotros.php alone is a "pick a type" form; the listings are at ?tipo=N.
        # Some types have no listings at the moment (an empty page is not a breakage here).
        "index_urls": [
            "/ventacasa.php", "/ventadeptos.php", "/ventalocales.php",
            *[f"/ventaotros.php?tipo={n}" for n in (3, 5, 6, 7, 8, 9, 10, 11, 12)],
        ],
        "allow_empty_indexes": True,
        "operation": "sale",
        "pagination": {"type": "none"},
    },
    "card_selector": "td.txtbusc",
    "fields": {
        "publication_id": {"source": "selector_attr", "selector": "a.titbusc", "attr": "href", "regex": r"ID=(\d+)"},
        "canonical_url": {"source": "selector_attr", "selector": "a.titbusc", "attr": "href", "absolute_url": True},
        "price": {
            "source": "selector_text", "selector": "a.titbusc", "regex": r"(U\$S\s*[\d.]+)",
            "transform": "price_amount",
        },
        "currency": {
            "source": "selector_text", "selector": "a.titbusc", "regex": r"(U\$S\s*[\d.]+)", "transform": "currency",
        },
        "address_block": {
            "source": "selector_text", "selector": "a.titbusc", "regex": r"U\$S\s*[\d.]+\s+([^,]+),",
            "transform": "strip",
        },
        "neighborhood": {
            "source": "selector_text", "selector": "a.titbusc", "regex": r",\s*([^,]+),\s*Capital Federal",
            "transform": "neighborhood",
        },
        "property_type": {"source": "card_text", "regex": _TYPE_RX},
        "surface_m2": {"source": "card_text", "regex": r"(?i)(\d+(?:[.,]\d+)?)\s*m2", "transform": "m2"},
        "surface_kind": {"source": "const", "value": "covered"},
        "rooms": {"source": "card_text", "regex": r"(?i)(\d+)\s*dormitorios?", "transform": "first_int"},
    },
    "notes": (
        "Table layout; sale category pages (casas, deptos, locales, 9 'otros' types), each one page. "
        "Blurb text carries type, m2 ('80 m2 cubiertos') and bedrooms. Only listings in Capital "
        "Federal use the ', Capital Federal' tail."
    ),
}

# Lopez Magnolio (Issue #91): Houzez, but the preset's sale archive (/status/ventas/) and the
# site's own taxonomy link (/estado/venta/) both 404. The working sale listing is the search
# page behind the "Encontrar" form: /search-results/?status[]=venta, 15 cards per page with
# WordPress /page/N/ pagination (page segment before the query string). Prices are
# comma-thousands ("USD400,000"; "USD1" means "consultar"), and titles are street names, so the
# neighborhood is looked up in the address (many addresses carry none, or are in Brazil).
_LOPEZ_MAGNOLIO = preset_for(Platform.HOUZEZ)
_LOPEZ_MAGNOLIO["enumeration"]["index_urls"] = ["/search-results/?status%5B%5D=venta"]
_LOPEZ_MAGNOLIO["fields"]["price"] = {
    "source": "selector_text", "selector": "li.item-price", "transform": "price_amount_intl",
}
_LOPEZ_MAGNOLIO["fields"]["neighborhood"] = {
    "source": "selector_text", "selector": "address.item-address", "regex": _KNOWN_NEIGHBORHOOD_RX,
    "transform": "neighborhood",
}
_LOPEZ_MAGNOLIO["notes"] = (
    "Houzez, but sale listings live at /search-results/?status[]=venta (15 per page, /page/N/ before "
    "the query). Comma-thousands prices; USD1 = consultar. Mixes Argentina and Brazil listings."
)

# Agencies on the Argenprop/Adinco site template (Issue #93: antar, bercovich, danielcohen). Their catalog
# pages are empty shells: the browser asks the site's own backend for the listings with a JSON search,
#   POST /api/properties {"realEstateId": N, "options": {"page": 1, "conditions": {...}, "order": {...}}}
# and gets a Laravel page back ({"data": [...], "meta": {"last_page", "total", ...}}). That POST changes
# nothing on the site (it is the search the page itself sends), so the owner authorised it for these
# sites (2026-10-04); the spec must say read_only, the endpoint must be allowed by robots.txt, and every
# politeness rule of a normal crawl applies. The agencies only differ by realEstateId. A listing's own
# page is /<realEstate.slug>-<code>; neighborhood is not in the data (address is street + number).
def _adinco(real_estate_id, agency):
    return {
        "source_type": "structured",
        "enumeration": {"mode": "api", "operation": "sale"},
        "api": {
            "method": "POST", "url": "/api/properties", "read_only": True,
            "body": {
                "realEstateId": real_estate_id,
                "options": {
                    "page": 1,
                    "conditions": {"statusId": "1", "typeId": ",".join(str(n) for n in range(1, 16)),
                                   "operationId": 1},
                    "order": {"order": "created-desc"},
                },
            },
            "page_path": "options.page", "items_path": "data",
            "last_page_path": "meta.last_page", "total_path": "meta.total",
        },
        "fields": {
            "publication_id": {"source": "json", "key": "id"},
            "canonical_url": {
                "source": "json_template", "template": "/{realEstate.slug}-{code}", "absolute_url": True,
            },
            "property_type": {
                "source": "json", "key": "type", "regex": r"^(?:Tipo\s+)?(.+)$", "transform": "strip",
            },
            "address_block": {
                "source": "json_template", "template": "{address.street} {address.number}", "transform": "strip",
            },
            "neighborhood": {"source": "json", "key": "address.neighborhood", "transform": "neighborhood"},
            "price": {"source": "json", "key": "price", "transform": "price_amount"},
            "currency": {"source": "json", "key": "currencyId", "transform": "currency_word"},
            "surface_m2": {"source": "json", "key": "coveredArea", "transform": "m2"},
            "surface_kind": {"source": "const", "value": "covered"},
            "rooms": {"source": "json", "key": "rooms", "transform": "positive_int"},
        },
        "notes": (
            f"{agency}: Argenprop/Adinco template. Listings come from a read-only JSON search "
            "(POST /api/properties, 10 per page, meta.total checked for completeness). "
            "No neighborhood in the data, only street + number."
        ),
    }


_ANTAR = _adinco(12435, "Antar")
_BERCOVICH = _adinco(7916, "Bercovich")
_DANIEL_COHEN = _adinco(7442, "Daniel Cohen")

# Campitelli Inmuebles (Issue #150): the site left Tokko; its catalog page is an empty shell that loads
#   GET /api/proxy.php?operacion=V&page=<n>&per_page=18
# (Laravel-style page: data[], total, last_page). A plain GET, so no read_only flag is needed; robots.txt
# answers 404 (no restrictions) and the usual politeness applies. The listing's own page is
# /ficha.php?ficha=<sucursal><id>. Many rows are garages and lots: the search's property types filter them.
_CAMPITELLI = {
    "source_type": "structured",
    "enumeration": {"mode": "api", "operation": "sale"},
    "api": {
        "method": "GET", "url": "/api/proxy.php", "query": {"operacion": "V", "per_page": 18},
        "page_param": "page", "items_path": "data", "last_page_path": "last_page", "total_path": "total",
    },
    "fields": {
        "publication_id": {"source": "json_template", "template": "{sucursal}{id}"},
        "canonical_url": {
            "source": "json_template", "template": "/ficha.php?ficha={sucursal}{id}", "absolute_url": True,
        },
        "property_type": {"source": "json", "key": "data.tipologia", "transform": "strip"},
        "address_block": {"source": "json", "key": "ubicacion.direccion", "transform": "strip"},
        "neighborhood": {"source": "json", "key": "ubicacion.barrio", "transform": "neighborhood"},
        "price": {"source": "json", "key": "valores.venta", "transform": "price_amount"},
        "currency": {"source": "json", "key": "valores.moneda_venta_simbolo", "transform": "currency_word"},
        "surface_m2": {"source": "json", "key": "superficies.cubierta", "transform": "m2"},
        "surface_kind": {"source": "const", "value": "covered"},
        "rooms": {"source": "json", "key": "data.ambientes.ambientes", "transform": "positive_int"},
    },
    "notes": (
        "Campitelli: JSON catalog API (GET /api/proxy.php, 18 per page, total checked for completeness); "
        "listing page /ficha.php?ficha=<sucursal><id>."
    ),
}

# Interwin (Issue #72): a Next.js site whose result pages always carry the same first 24 units, so the list comes
# from sitemap.xml (units only, no developments) and the facts from each unit's own page, 80 per run.
_INTERWIN = {
    "source_type": "structured",
    "enumeration": {"mode": "sitemap", "operation": "sale", "sitemap_url": "/sitemap.xml",
                    "id_regex": r"^/propiedades/(\d+)/?$"},
    "json": {"flight_key": "property"},
    # "Venta | Alquiler" is offered both ways and counts as a sale.
    "require": {"operationType": r"(?i)\bventa\b", "postingType": r"(?i)^propiedad$"},
    "fields": {
        "publication_id": {"source": "json", "key": "id"},
        "canonical_url": {"source": "json_template", "template": "/propiedades/{id}", "absolute_url": True},
        "property_type": {"source": "json", "key": "realEstateType", "transform": "strip"},
        "address_block": {"source": "json", "key": "address", "transform": "strip"},
        "neighborhood": {"source": "json", "key": "fullLocation", "transform": "tokko_location"},
        "price": {"source": "json", "key": "saleAmountUSD", "transform": "number"},
        "currency": {"source": "const", "value": "USD"},
        "covered_m2": {"source": "json", "key": "coveredArea", "transform": "number"},
        "total_m2": {"source": "json", "key": "totalArea", "transform": "number"},
        "rooms": {"source": "json", "key": "rooms", "transform": "positive_int"},
        "main_photo_url": {"source": "json", "key": "files.0.url", "regex": r"(?i)^(https://\S+\.(?:jpe?g|png|webp))$"},
    },
    "notes": "Interwin: ids from sitemap.xml, facts from each unit's page (Next.js flight data), sales only.",
}


SITE_SPECS = {
    "interwin.com.ar": _INTERWIN,
    "guimatpropiedades.com.ar": _GUIMAT,
    "vegavende.com": _VEGA_VENDE,
    "migliorisi.com.ar": _MIGLIORISI,
    "marcoliniprop.com": _MARCOLINI,
    "horanis.ar": _HORANIS,
    "raulpita.com": _RAULPITA,
    "desimonegrillo.com.ar": _DESIMONE,
    "oppel.com.ar": _OPPEL,
    "aranalfe.com": _ARANALFE,
    "achavalcornejo.com": _ACHAVAL,
    "beigel.com.ar": _BEIGEL,
    "inmobiliariavillanueva.com": _VILLANUEVA,
    "ashardjian.com.ar": _ASHARDJIAN,
    "lopezmagnolio.com": _LOPEZ_MAGNOLIO,
    "antarpropiedades.com.ar": _ANTAR,
    "campitelliinmuebles.com.ar": _CAMPITELLI,
    "bercovichprop.com.ar": _BERCOVICH,
    "danielcohenprop.com.ar": _DANIEL_COHEN,
}


def spec_for_host(host):
    """Return a deep copy of the hand-authored spec for a hostname, or None."""
    spec = SITE_SPECS.get((host or "").lower().removeprefix("www."))
    return copy.deepcopy(spec) if spec else None


# Reviewed *patches* merged onto a site's stored spec (Issue #297): for a site onboarded by synthesis
# whose config is right except for one missing piece, so the repair needs no copy of the whole spec
# (and works for whatever older version the owner's database holds). ``config_repair`` proposes the
# patched spec for a paused or stale site; the proposal is dry-run crawled and gated like any other.
SPEC_PATCHES = {
    # Cavallari: catalog cards show only the address; the detail page publishes the type as a
    # labelled fact ("Tipo de propiedad: PH", /index.php/property/137/en/segurola_1786). The colon is
    # required so a search form's "Tipo de propiedad" select on the same page is not read as one.
    "cavallaripropiedades.com.ar": {
        "detail_fetch": {
            "enabled": True,
            "only_if_missing": ["property_type"],
            "max_per_run": 60,
            "fields": {
                "property_type": {
                    "source": "card_text",
                    "regex": r"(?i)(?:tipo\s+de\s+propiedad|property\s+type)\s*:\s*([^:]{1,40})",
                    "transform": "property_type_label",
                },
            },
        },
    },
}


def _merge(base, patch):
    """``base`` with ``patch`` merged in: dicts recursively, lists as a union, anything else replaced."""
    out = copy.deepcopy(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        elif isinstance(value, list) and isinstance(out.get(key), list):
            out[key] = out[key] + [v for v in value if v not in out[key]]
        else:
            out[key] = copy.deepcopy(value)
    return out


def patched_spec(host, spec):
    """``spec`` with the reviewed patch registered for ``host`` merged in, or None (no patch)."""
    patch = SPEC_PATCHES.get((host or "").lower().removeprefix("www."))
    return _merge(spec or {}, patch) if patch else None


_TYPE_DETAIL_HOSTS = {
    "achavalcornejo.com", "desimonegrillo.com.ar", "aranalfe.com", "brick.com.ar", "donofrioprop.com.ar",
}


def effective_spec(host, spec):
    """Extend stored configs at runtime without changing their IDs or reviewed status."""
    host = (host or "").lower().removeprefix("www.")
    if not spec or (host not in _TYPE_DETAIL_HOSTS and host != "ccacciapropiedades.com.ar"):
        return spec
    detail = spec.get("detail_fetch") or {}
    if host in _TYPE_DETAIL_HOSTS:
        if detail.get("enabled") is False:
            return spec
        extractor = detail.get("fields", {}).get("property_type") or {"source": "detail_type"}
    else:
        extractor = {
            "source": "card_text", "regex": r"(?i)tipo\s+de\s+unidad\s*:\s*([^:]{1,40})",
            "transform": "property_type_label",
        }
    targets = detail.get("only_if_missing") or list(detail.get("fields", {}))
    result = copy.deepcopy(spec)
    result["detail_fetch"] = {
        **detail, "enabled": True, "satisfied_by_any": False,
        "only_if_missing": list(dict.fromkeys([*targets, "property_type"])),
        "fields": {**detail.get("fields", {}), "property_type": copy.deepcopy(extractor)},
    }
    if host in _TYPE_DETAIL_HOSTS:
        result["detail_fetch"]["same_origin"] = True
    return result
