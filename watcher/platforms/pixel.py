"""Pixel Inmobiliario adapter (e.g. Mandia Propiedades).

HTML scraping only — Pixel has no public API. The listing index
(``/listing?user_id={id}&purpose=sale``) is server-rendered with all minimal
fields on each card; pagination is explicit (`?page=N` with `rel="next"`), so
enumeration walks pages until no `rel="next"` link (the complete signal that
gates delisting). The stable id is the displayed **Código**, not the `/ad/`
slug. Pixel runs a shared-listings network, so a card may belong to another
agency (captured as ``source_agency`` where shown; defaults to the site owner).
"""
import re
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from ..models import Platform
from ..normalize import (
    infer_property_type,
    normalize_neighborhood,
    parse_m2,
    parse_price,
    parse_rooms,
)
from .attributes import extract_attributes, photo_candidate
from .base import Adapter, CrawlResult, ParsedListing
from .catalog import read_page

_CODE_RE = re.compile(r"[Cc]ódigo:\s*(\d+)")
_NEXT_MARKER = 'rel="next"'
_MAX_PAGES = 50
_MIN_PAGE_BYTES = 5000
_SOLD_WORDS = {"vendido": "sold", "reservado": "reserved", "alquilado": "sold"}


def _clean(text):
    return " ".join((text or "").split())


def _surface_kind(text):
    low = (text or "").lower()
    if "cubier" in low:
        return "covered"
    if "terreno" in low:
        return "land"
    if "total" in low:
        return "total"
    return "unknown"


class PixelAdapter(Adapter):
    platform = Platform.PIXEL
    operation_default = "sale"

    def _index_url(self, page=1):
        uid = (self.site.site_config or {}).get("user_id", "")
        url = urljoin(self.site.base_url, f"/listing?user_id={uid}&purpose=sale")
        return url if page == 1 else f"{url}&page={page}"

    def parse_cards(self, html):
        tree = HTMLParser(html or "")
        listings = []
        for card in tree.css("div.thumbnail_one"):
            parsed = self._parse_card(card)
            if parsed is not None:
                listings.append(parsed)
        return listings

    def _parse_card(self, card):
        text = card.text(deep=True)
        m = _CODE_RE.search(text)
        if not m:
            return None  # no stable id -> skip rather than key on the volatile slug
        publication_id = m.group(1)

        link = card.css_first("a[href*='/ad/']")
        href = link.attributes.get("href", "") if link else ""
        canonical_url = urljoin(self.site.base_url, href) if href else ""

        # price + surface live in .area_price (<p> price, <span> surface)
        native_price, native_currency = None, ""
        covered_m2 = total_m2 = None
        surface_kind = "unknown"
        area = card.css_first(".area_price")
        if area:
            price_p = area.css_first("p")
            if price_p:
                native_price, native_currency = parse_price(price_p.text())
            span = area.css_first("span")
            if span:
                surface_kind = _surface_kind(span.text())
                value = parse_m2(span.text())
                if surface_kind == "covered":
                    covered_m2 = value
                elif surface_kind == "total":
                    total_m2 = value
                # land -> not floor area; leave both None

        # property type: the post_author carrying the building icon
        property_type = ""
        for pa in card.css(".post_author"):
            if pa.css_first("i.fa-building"):
                property_type = _clean(pa.text())
                break

        # rooms: the element carrying the bed icon ("3 Dormitorios")
        rooms = None
        bed = card.css_first("i.fa-bed")
        if bed and bed.parent:
            rooms = parse_rooms(_clean(bed.parent.text()).split(" ")[0])

        # location: "{neighborhood} , {address}" (address may contain commas)
        neighborhood = address_block = ""
        marker = card.css_first("i.fa-map-marker")
        if marker and marker.parent:
            loc = _clean(marker.parent.text())
            head, _, tail = loc.partition(",")
            neighborhood = normalize_neighborhood(head)
            address_block = tail.strip()

        # availability: a "Vendido"/"Reservado" badge means not an active listing
        availability = "available"
        featured = card.css_first(".Featured")
        if featured:
            availability = _SOLD_WORDS.get(_clean(featured.text()).lower(), "available")

        parsed = ParsedListing(
            publication_id=publication_id,
            canonical_url=canonical_url,
            operation_type=self.operation_default,
            property_type=property_type or infer_property_type(canonical_url, text),
            neighborhood=neighborhood,
            address_block=address_block,
            native_price=native_price,
            native_currency=native_currency,
            covered_m2=covered_m2,
            total_m2=total_m2,
            surface_kind=surface_kind,
            rooms=rooms,
            availability=availability,
        )
        structured = {}
        for item in card.css(".post_author, .ft_area, .area_price span, [class*='feature']"):
            value = _clean(item.text(deep=True))
            label, separator, raw = value.partition(":")
            if separator and label and raw:
                structured[label] = raw.strip()
        photo = next((photo_candidate(img) for img in card.css("img")
                      if photo_candidate(img)), "")
        initial = {name: getattr(parsed, name) for name in ("covered_m2", "total_m2", "rooms")
                   if getattr(parsed, name) is not None}
        sources = {name: "card" for name in initial}
        values, sources = extract_attributes(
            structured=structured, text=text, base_url=self.site.base_url,
            photo_url=photo, initial=initial, initial_sources=sources,
        )
        for name, value in values.items():
            if hasattr(parsed, name):
                setattr(parsed, name, value)
        parsed.attribute_sources = sources
        return parsed

    def _catalog_page(self, body):
        return self.parse_cards(body), {"next": _NEXT_MARKER in body, "large": len(body) > _MIN_PAGE_BYTES}

    def crawl(self):
        result = CrawlResult()
        seen = set()

        def add(cards):
            for c in cards:
                if c.publication_id not in seen:
                    seen.add(c.publication_id)
                    result.listings.append(c)

        page = 1
        while page <= _MAX_PAGES:
            resp = read_page(self, self._index_url(page), self._catalog_page)
            result.pages_fetched += 1
            if resp.status != 200:
                result.note = f"page {page} returned HTTP {resp.status}"
                return result
            cards = resp.rows
            if not cards and page == 1 and resp.meta["large"]:
                result.anomaly = True
                result.note = "page 1: HTTP 200 + substantial body but no cards parsed"
                return result
            if not cards and page > 1:
                result.note = f"page {page}: expected cards after a next link"
                return result
            add(cards)
            if not resp.meta["next"]:
                result.complete = True  # no next link -> reached the last page
                return result
            page += 1

        result.note = f"hit MAX_PAGES={_MAX_PAGES} safety bound"
        return result
