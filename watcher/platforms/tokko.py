"""Tokko Broker adapter.

Parses the server-rendered category result *cards* (every minimal field is on
the card, M1 Change #1 — detail pages are not fetched). Enumeration walks the
infinite-scroll endpoint ``/{category}?p=N`` until the ``--NoMoreProperties--``
sentinel fragment (M1 Change #2). Numeric id comes from ``prop-id`` / the
``/p/{ID}`` URL, not the displayed reference code (M1 Change #4).
"""
import re
from urllib.parse import urljoin

from selectolax.parser import HTMLParser

from ..models import Platform
from ..normalize import (
    normalize_neighborhood,
    normalize_operation,
    parse_m2,
    parse_price,
    parse_rooms,
)
from .base import Adapter, CrawlResult, ParsedListing

SENTINEL = "--NoMoreProperties--"
_PRICE_RE = re.compile(r"(?:USD|U\$S|US\$|\$)\s*[\d.,]+")
_ID_RE = re.compile(r"/p/(\d+)-")
# "{Type} en {Operation}   en {Neighborhood}, {Province}"
_TIPO_UB_RE = re.compile(
    r"^(?P<type>.+?)\s+en\s+(?P<op>Venta|Alquiler(?:\s+[Tt]emporario)?)\s+en\s+(?P<loc>.+)$",
    re.IGNORECASE,
)
_MAX_PAGES = 50  # safety bound; Hakim is ~4 pages
# A real category page is ~100KB+. Below this we don't treat "0 cards" as a
# structural break (could be a tiny error body, handled as a normal failure).
_MIN_PAGE_BYTES = 5000


def _first_div_text(node):
    if node is None:
        return ""
    div = node.css_first("div")
    return div.text(strip=True) if div else node.text(strip=True)


def _icon_src(node):
    if node is None:
        return ""
    img = node.css_first("img")
    return img.attributes.get("src", "") if img else ""


class TokkoAdapter(Adapter):
    platform = Platform.TOKKO
    # Sale-operation category. Operation is set per-category, not guessed.
    default_category_path = "/Venta"
    operation_default = "sale"

    @property
    def category_path(self):
        """The sale-catalog path, overridable per site (Prompt #25).

        Most Tokko sites serve the classic server-rendered card catalog at
        ``/Venta``; a few expose it under a different slug or a query-filtered
        URL (e.g. ``/comprar`` or ``/propiedades?operationType[]=venta``). A
        site can override via ``site_config['tokko_category_path']`` without a
        new adapter. NOTE: this only redirects *where* we enumerate — a site
        whose catalog is JS-rendered or uses a non-classic card template still
        needs a themed parser (that is not what this override provides).
        """
        cfg = getattr(self.site, "site_config", None) or {}
        return cfg.get("tokko_category_path") or self.default_category_path

    def _page_url(self, base, page):
        """Page-N URL, appending the ``p=`` param with the right separator so a
        query-filtered category path (already containing ``?``) paginates too."""
        path = self.category_path
        sep = "&" if "?" in path else "?"
        return urljoin(base, f"{path}{sep}p={page}")

    def parse_cards(self, html):
        tree = HTMLParser(html or "")
        listings = []
        for li in tree.css("li[prop-id]"):
            listing = self._parse_card(li)
            if listing is not None:
                listings.append(listing)
        return listings

    def _parse_card(self, li):
        pub_id = (li.attributes.get("prop-id") or "").strip()

        link = li.css_first("a[href^='/p/']")
        href = link.attributes.get("href", "") if link else ""
        if not pub_id and href:
            m = _ID_RE.search(href)
            pub_id = m.group(1) if m else ""
        if not pub_id:
            return None
        canonical_url = urljoin(self.site.base_url, href) if href else ""

        # type / operation / neighborhood
        tipo_ub = ""
        node = li.css_first(".prop-desc-tipo-ub")
        if node:
            tipo_ub = node.text(strip=True)
        property_type, operation, neighborhood = self._parse_tipo_ub(tipo_ub)

        dir_node = li.css_first(".prop-desc-dir")
        address_block = dir_node.text(strip=True) if dir_node else ""

        # surface: kind disambiguated by the icon filename
        pd = li.css_first(".prop-data")
        surface = parse_m2(_first_div_text(pd))
        icon = _icon_src(pd)
        covered_m2 = total_m2 = None
        surface_kind = "unknown"
        if "supcubierta" in icon:
            covered_m2, surface_kind = surface, "covered"
        elif "suptotalconst" in icon:
            total_m2, surface_kind = surface, "total"
        elif "supterreno" in icon:
            surface_kind = "land"  # land area, not floor area -> not match_m2

        # rooms: only when prop-data2 actually holds dormitorios/ambientes,
        # never expensas ($ ...) or disposicion ("Este") (M1 Change #3 trap)
        pd2 = li.css_first(".prop-data2")
        icon2 = _icon_src(pd2)
        rooms = None
        if "dormitorios" in icon2 or "ambientes" in icon2:
            rooms = parse_rooms(_first_div_text(pd2))

        # sale price (never the expensas value): first currency-prefixed number
        native_price, native_currency = None, ""
        pv = li.css_first(".prop-valor-nro")
        if pv:
            m = _PRICE_RE.search(pv.text(deep=True))
            if m:
                native_price, native_currency = parse_price(m.group(0))

        return ParsedListing(
            publication_id=pub_id,
            canonical_url=canonical_url,
            operation_type=operation or self.operation_default,
            property_type=property_type,
            neighborhood=neighborhood,
            address_block=address_block,
            native_price=native_price,
            native_currency=native_currency,
            covered_m2=covered_m2,
            total_m2=total_m2,
            surface_kind=surface_kind,
            rooms=rooms,
        )

    @staticmethod
    def _parse_tipo_ub(text):
        m = _TIPO_UB_RE.match(text or "")
        if not m:
            return "", "", ""
        property_type = m.group("type").strip()
        operation = normalize_operation(m.group("op"))
        neighborhood = normalize_neighborhood(m.group("loc"))
        return property_type, operation, neighborhood

    def crawl(self):
        base = self.site.base_url
        result = CrawlResult()
        seen = set()

        def add(cards):
            for c in cards:
                if c.publication_id not in seen:
                    seen.add(c.publication_id)
                    result.listings.append(c)

        # page 1 = full HTML page
        resp = self.client.get(urljoin(base, self.category_path))
        result.pages_fetched += 1
        if resp.status_code != 200:
            result.note = f"page 1 returned HTTP {resp.status_code}"
            return result
        page1_cards = self.parse_cards(resp.text)
        if not page1_cards and len(resp.text) > _MIN_PAGE_BYTES:
            # 200 + substantial body but nothing parsed -> template changed.
            result.anomaly = True
            result.note = "page 1: HTTP 200 + substantial body but no cards parsed"
            return result
        add(page1_cards)

        # subsequent pages = AJAX fragments, until the sentinel fragment
        page = 2
        while page <= _MAX_PAGES:
            url = self._page_url(base, page)
            resp = self.client.get(url)
            result.pages_fetched += 1
            if resp.status_code != 200:
                result.note = f"page {page} returned HTTP {resp.status_code}"
                return result
            body = resp.text
            if SENTINEL in body:
                result.complete = True
                return result
            cards = self.parse_cards(body)
            if not cards:
                # 200 + body, no sentinel, no cards -> structure changed
                result.anomaly = True
                result.note = f"page {page}: 200 but no cards and no end sentinel"
                return result
            add(cards)
            page += 1

        result.note = f"hit MAX_PAGES={_MAX_PAGES} safety bound"
        return result
