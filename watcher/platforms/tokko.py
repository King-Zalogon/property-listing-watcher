"""Tokko Broker adapter — multi-theme.

Parses the server-rendered category result *cards* (every minimal field is on
the card, M1 Change #1 — detail pages are not fetched). Enumeration walks the
infinite-scroll endpoint ``/{category}?p=N`` until the ``--NoMoreProperties--``
sentinel fragment (M1 Change #2), identical across themes. Numeric id comes from
``prop-id`` / the ``/p/{ID}`` URL, not the displayed reference code (M1 #4) —
also constant across themes.

Tokko ships several card *templates*. Only the card container selector and the
per-field selectors differ; everything else (fetcher, rate limit, robots, AR
number parsing, neighborhood normalization, surface_kind, breakage detection,
pagination, the prop-id id convention) is shared. Themes (Prompt #26, Issue #22):

  classic  ``li[prop-id]``            fields .prop-desc-*/.prop-valor-nro/.prop-data
  Theme B  ``div[prop-id]`` (.feat_property)  fields .fp_price/.card-address/.prop-card-red-text/.prop_details
  Theme C  ``a[prop-id]`` (.propiedad)        fields .prop_op|.prop_operation/.prop_dir/.prop_titulo/.prop_datos .prop_dato
  Theme D  ``a.property`` -> ``/propiedad/{slug}-{id}`` (Civile, Issue #71)  fields .info small/.info h4/.amerities icons

Theme D is a different front end, not just a card template: its ``/propiedad/``
slug ends in the Tokko id, the catalog lives at a site-specific path (set
``site_config['tokko_category_path']``, e.g. ``/comprar``) and is paginated as
full pages via ``?page=N`` with ``a[rel=next]``, not ``?p=N`` + sentinel.

Type / operation / neighborhood are read from the ``/p/{id}-{Type}-en-{Op}-en-
{Neighborhood}-{Address}`` slug — a grammar shared by all themes — which is more
robust than the (theme- and even site-variant-specific) card text layout.
"""
import json
import re
import unicodedata
from urllib.parse import urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from ..models import Platform
from ..normalize import (
    infer_property_type,
    normalize_neighborhood,
    normalize_operation,
    parse_m2,
    parse_price,
    parse_rooms,
)
from .attributes import extract_attributes, photo_candidate
from .base import Adapter, CrawlResult, ParsedListing
from .catalog import read_page

SENTINEL = "--NoMoreProperties--"
_PRICE_RE = re.compile(r"(?:USD|U\$S|US\$|\$)\s*[\d.,]+")
_ID_RE = re.compile(r"/p/(\d+)-")
# Theme B's price element: .fp_price, or .price-list-tag on its "card-prop-short-wide" variant (Issue #396).
_THEME_B_PRICE = ".fp_price, .price-list-tag"
# "{Type} en {Operation}   en {Neighborhood}, {Province}"
_TIPO_UB_RE = re.compile(
    r"^(?P<type>.+?)\s+en\s+(?P<op>Venta|Alquiler(?:\s+[Tt]emporario)?)\s+en\s+(?P<loc>.+)$",
    re.IGNORECASE,
)
# Slug: "/p/{id}-{Type}-en-{Operation}-en-{Neighborhood}-{Address}" (all themes).
_SLUG_RE = re.compile(r"/p/\d+-(?P<rest>.+)$")
# Theme D: "/propiedad/{type}-de-{n}-ambientes-en-{op}-en-{hood}-{address}-{id}".
_D_SLUG_RE = re.compile(r"/propiedad/(?P<rest>.+)-(?P<id>\d+)/?$")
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


def _fold(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s or "")
                   if not unicodedata.combining(c)).lower().strip()


def _slug_fields(url):
    """(type, operation, tail) from a /p/ slug. tail = neighborhood + address,
    space-joined; the caller subtracts a known address to isolate the hood."""
    m = _SLUG_RE.search(url or "")
    if not m:
        return "", "", ""
    parts = m.group("rest").split("-en-")
    stype = parts[0].replace("-", " ").strip() if parts else ""
    op = parts[1].replace("-", " ").strip() if len(parts) > 1 else ""
    tail = "-en-".join(parts[2:]).replace("-", " ").strip() if len(parts) > 2 else ""
    return stype, op, tail


def _neighborhood(tail, address):
    """Neighborhood = the slug tail with the (separately extracted) address
    suffix removed, then alias-normalized. Robust to messy addresses because it
    subtracts the exact address string the card exposed."""
    t, a = tail.strip(), (address or "").strip()
    if a and _fold(t).endswith(_fold(a)):
        # slice on the raw (unfolded) string using a length that matches the tail
        nb = t[: len(t) - len(a)].strip(" ,-")
    else:
        nb = t
    return normalize_neighborhood(nb)


def _alnum_tokens(s):
    return re.findall(r"[a-z0-9]+", _fold(s))


def _neighborhood_by_tokens(tail, address):
    """Theme D: the slug tail minus the card's address, compared token by
    token so "Holmberg 3495 3° C" still matches "holmberg-3495-3-c"."""
    t, a = _alnum_tokens(tail), _alnum_tokens(address)
    if a and len(t) > len(a) and t[-len(a):] == a:
        t = t[: -len(a)]
    # The slug is lowercase: title-case it so a neighborhood outside the alias
    # map reads "Saavedra", like the other themes, not "saavedra".
    return normalize_neighborhood(" ".join(t).title())


def _surface_and_rooms(chip_texts):
    """Label-based extraction from a card's data chips (Theme B/C). Returns
    (covered_m2, total_m2, rooms, surface_kind). A 0-value covered surface
    (some Theme C sites emit 'Superficie cubierta: 0.0 m²') is treated as
    absent so it falls through to the total figure."""
    covered = total = land = rooms = None
    for raw in chip_texts:
        if ":" not in raw:
            continue
        label, _, val = raw.partition(":")
        lbl = _fold(label)
        if "superficie cubierta" in lbl:
            covered = parse_m2(val)
        elif "terreno" in lbl:
            land = parse_m2(val)
        elif ("total construido" in lbl or "total construida" in lbl
              or "superficie total" in lbl):
            total = parse_m2(val)
        elif "dormitorio" in lbl or "ambiente" in lbl:
            rooms = parse_rooms(val.strip()) or rooms
    if covered is not None and covered <= 0:
        covered = None
    if covered is not None:
        kind = "covered"
    elif total is not None:
        kind = "total"
    elif land is not None:
        kind = "land"
    else:
        kind = "unknown"
    return covered, total, rooms, kind


class TokkoAdapter(Adapter):
    platform = Platform.TOKKO
    # Sale-operation category. Operation is set per-category, not guessed.
    default_category_path = "/Venta"
    operation_default = "sale"

    def __init__(self, site, client):
        super().__init__(site, client)
        self.detected_theme = None

    @property
    def category_path(self):
        """The sale-catalog path, overridable per site (Prompt #25).

        A site can override via ``site_config['tokko_category_path']`` without a
        new adapter. NOTE: this only redirects *where* we enumerate — it does not
        change card parsing (that is theme-driven, below).
        """
        cfg = getattr(self.site, "site_config", None) or {}
        return cfg.get("tokko_category_path") or self.default_category_path

    def _page_url(self, base, page):
        path = self.category_path
        sep = "&" if "?" in path else "?"
        return urljoin(base, f"{path}{sep}p={page}")

    # --- theme detection + dispatch -----------------------------------------

    @staticmethod
    def _detect_theme(tree):
        """Which Tokko card template this page uses, by which selector matches.
        Checked fresh on every page (one CSS query — never stale, so a site
        switching themes is picked up automatically; Prompt #26 Part A)."""
        if tree.css_first("li[prop-id]"):
            return "classic"
        if any(d.css_first(_THEME_B_PRICE) for d in tree.css("div[prop-id]")):
            return "b"
        if any(a.css_first(".propiedad") for a in tree.css("a[prop-id]")):
            return "c"
        if any(a.css_first(".info h4") for a in tree.css("a.property[href*='/propiedad/']")):
            return "d"
        return None

    def parse_cards(self, html):
        tree = HTMLParser(html or "")
        structured_by_id = self._structured_records(tree)
        theme = self._detect_theme(tree)
        self.detected_theme = theme
        if theme == "classic":
            nodes, parse = tree.css("li[prop-id]"), self._parse_classic_card
        elif theme == "b":
            nodes = [d for d in tree.css("div[prop-id]") if d.css_first(_THEME_B_PRICE)]
            parse = self._parse_theme_b_card
        elif theme == "c":
            nodes = [a for a in tree.css("a[prop-id]") if a.css_first(".propiedad")]
            parse = self._parse_theme_c_card
        elif theme == "d":
            nodes = [a for a in tree.css("a.property[href*='/propiedad/']") if a.css_first(".info h4")]
            parse = self._parse_theme_d_card
        else:
            return []
        listings = []
        for node in nodes:
            listing = parse(node)
            if listing is not None:
                record = structured_by_id.get(listing.publication_id, {})
                structured = dict(record)
                if isinstance(record.get("attributes"), dict):
                    structured.update(record["attributes"])
                structured.update(self._labelled_card_fields(node))
                description = record.get("description") or record.get("description_only") or ""
                card_text = node.text(deep=True)
                photo = next((photo_candidate(img) for img in node.css("img")
                              if photo_candidate(img)), "")
                initial = {name: getattr(listing, name) for name in
                           ("covered_m2", "total_m2", "rooms")
                           if getattr(listing, name) is not None}
                sources = {name: "card" for name in initial}
                values, sources = extract_attributes(
                    structured=structured, text=f"{description} {card_text}",
                    base_url=self.site.base_url, photo_url=photo,
                    initial=initial, initial_sources=sources,
                )
                for name, value in values.items():
                    if hasattr(listing, name):
                        setattr(listing, name, value)
                listing.attribute_sources = sources
                listings.append(listing)
        if theme == "d":
            listings = self._one_per_id(listings)
        return listings

    @staticmethod
    def _structured_records(tree):
        """Index Tokko's already-present catalog JSON without extra requests."""
        records = {}
        decoder = json.JSONDecoder()
        for script in tree.css("script"):
            source = script.text()
            match = re.search(r"\b(?:var|let|const)\s+properties\s*=\s*", source)
            if not match:
                continue
            try:
                payload, _ = decoder.raw_decode(source[match.end():])
            except (json.JSONDecodeError, TypeError):
                continue
            if not isinstance(payload, list):
                continue
            for record in payload:
                if not isinstance(record, dict):
                    continue
                identifier = record.get("tokko_id") or record.get("publication_id")
                if identifier:
                    records[str(identifier)] = record
        return records

    @staticmethod
    def _labelled_card_fields(node):
        """Turn visible label/value rows into structured inputs for the extractor."""
        fields = {}
        for item in node.css(
            ".prop_details .list-inline-item, .prop_datos .prop_dato, "
            ".amerities .item, .prop-data, .prop-data2, .prop-data3"
        ):
            text = " ".join(item.text(deep=True).split())
            label, separator, value = text.partition(":")
            if separator and label.strip() and value.strip():
                fields[label.strip()] = value.strip()
                continue
            icon = _icon_src(item).lower()
            value = _first_div_text(item)
            if "expensas" in icon and value:
                fields["expensas"] = value
            elif "banos" in icon or "bathroom" in icon:
                if value:
                    fields["bathrooms"] = value
        return fields

    @staticmethod
    def _one_per_id(listings):
        """Theme D pages render every card twice (the second copy has no
        price): keep one per id, preferring the one that shows a price."""
        best = {}
        for pl in listings:
            cur = best.get(pl.publication_id)
            if cur is None or (cur.native_price is None and pl.native_price is not None):
                best[pl.publication_id] = pl
        return list(best.values())

    # --- classic theme (unchanged behaviour) --------------------------------

    def _parse_classic_card(self, li):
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
            property_type=property_type or infer_property_type(canonical_url, li.text(deep=True)),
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

    # --- Theme B: div[prop-id].feat_property (.fp_price/.card-address/...) ---
    # Also its "card-prop-short-wide" variant (arochapropiedades, Issue #396): the price in
    # .price-list-tag, the type in p.text-thm, the address beside a .flaticon-placeholder pin.

    def _parse_theme_b_card(self, div):
        pub_id = (div.attributes.get("prop-id") or "").strip()
        link = div.css_first("a[href^='/p/']")
        href = link.attributes.get("href", "") if link else ""
        if not pub_id and href:
            m = _ID_RE.search(href)
            pub_id = m.group(1) if m else ""
        if not pub_id:
            return None
        canonical_url = urljoin(self.site.base_url, href) if href else ""

        stype, sop, tail = _slug_fields(href)
        # price: .fp_price (.price-list-tag on the "card-prop-short-wide" variant) is an isolated
        # element (no expensas trap here).
        price_node = div.css_first(_THEME_B_PRICE)
        native_price, native_currency = (parse_price(price_node.text(strip=True))
                                         if price_node else (None, ""))
        addr_node = div.css_first(".card-address")
        if addr_node is None:                 # the variant: <p><span class="flaticon-placeholder"> Pringles al 1000</p>
            pin = div.css_first(".flaticon-placeholder")
            addr_node = pin.parent if pin is not None else None
        address_block = addr_node.text(strip=True) if addr_node else ""
        type_node = div.css_first(".prop-card-red-text, p.text-thm")
        property_type = (type_node.text(strip=True) if type_node else "") or stype

        chips = [n.text(strip=True) for n in div.css(".prop_details .list-inline-item")]
        covered_m2, total_m2, rooms, surface_kind = _surface_and_rooms(chips)

        return ParsedListing(
            publication_id=pub_id,
            canonical_url=canonical_url,
            operation_type=normalize_operation(sop) or self.operation_default,
            property_type=property_type or infer_property_type(canonical_url, div.text(deep=True)),
            neighborhood=_neighborhood(tail, address_block),
            address_block=address_block,
            native_price=native_price,
            native_currency=native_currency,
            covered_m2=covered_m2,
            total_m2=total_m2,
            surface_kind=surface_kind,
            rooms=rooms,
        )

    # --- Theme C: a[prop-id] .propiedad (.prop_op|.prop_operation/.prop_dir) -

    def _parse_theme_c_card(self, a):
        pub_id = (a.attributes.get("prop-id") or "").strip()
        href = a.attributes.get("href", "")
        if not pub_id and href:
            m = _ID_RE.search(href)
            pub_id = m.group(1) if m else ""
        if not pub_id:
            return None
        canonical_url = urljoin(self.site.base_url, href) if href else ""

        stype, sop, tail = _slug_fields(href)
        # price + operation live in .prop_op (Beit) or .prop_operation (Lincoln).
        op_node = a.css_first(".prop_op, .prop_operation")
        native_price, native_currency = (None, "")
        if op_node:
            m = _PRICE_RE.search(op_node.text(strip=True))
            if m:
                native_price, native_currency = parse_price(m.group(0))

        # address: right of the "|" in .prop_dir (Beit), else .prop_titulo (Lincoln).
        dir_node = a.css_first(".prop_dir")
        dir_text = dir_node.text(strip=True) if dir_node else ""
        if "|" in dir_text:
            address_block = dir_text.split("|", 1)[1].strip()
        else:
            tit = a.css_first(".prop_titulo")
            address_block = tit.text(strip=True) if tit else ""

        chips = [n.text(strip=True) for n in a.css(".prop_datos .prop_dato")]
        covered_m2, total_m2, rooms, surface_kind = _surface_and_rooms(chips)

        return ParsedListing(
            publication_id=pub_id,
            canonical_url=canonical_url,
            operation_type=normalize_operation(sop) or self.operation_default,
            property_type=stype or infer_property_type(canonical_url, a.text(deep=True)),
            neighborhood=_neighborhood(tail, address_block),
            address_block=address_block,
            native_price=native_price,
            native_currency=native_currency,
            covered_m2=covered_m2,
            total_m2=total_m2,
            surface_kind=surface_kind,
            rooms=rooms,
        )

    # --- Theme D: a.property -> /propiedad/{slug}-{id} (Civile, Issue #71) ---

    def _parse_theme_d_card(self, a):
        href = a.attributes.get("href", "")
        m = _D_SLUG_RE.search(href)
        if not m:
            return None
        pub_id = m.group("id")
        canonical_url = urljoin(self.site.base_url, href)
        parts = m.group("rest").split("-en-")
        sop = parts[1].replace("-", " ") if len(parts) > 1 else ""
        tail = " ".join(parts[2:]).replace("-", " ")

        info = a.css_first(".info")
        type_node = info.css_first("small") if info else None
        property_type = type_node.text(strip=True) if type_node else ""
        addr_node = info.css_first("h4.greylight-text") if info else None
        address_block = " ".join(addr_node.text(strip=True).split()) if addr_node else ""
        native_price, native_currency = None, ""
        for h4 in (info.css("h4") if info else []):
            pm = _PRICE_RE.search(h4.text(strip=True))
            if pm:
                native_price, native_currency = parse_price(pm.group(0))
                break

        # Surfaces are labelled only by their icon: "m2" = total, "mts-icon" =
        # covered (always the smaller of the two on the saved page).
        covered_m2 = total_m2 = rooms = None
        for item in a.css(".amerities .item"):
            icon = _icon_src(item).rsplit("/", 1)[-1].lower()
            val = item.css_first("small")
            text = val.text(strip=True) if val else ""
            if icon.startswith("mts-icon"):
                covered_m2 = parse_m2(text)
            elif icon.startswith("m2"):
                total_m2 = parse_m2(text)
            elif icon.startswith("ambientes"):
                rm = re.match(r"\s*(\d+)", text)   # "2  ambientes"
                rooms = int(rm.group(1)) if rm else None
        if covered_m2 is not None and covered_m2 <= 0:
            covered_m2 = None
        surface_kind = "covered" if covered_m2 is not None else "total" if total_m2 is not None else "unknown"

        return ParsedListing(
            publication_id=pub_id,
            canonical_url=canonical_url,
            operation_type=normalize_operation(sop) or self.operation_default,
            property_type=property_type or infer_property_type(canonical_url, a.text(deep=True)),
            neighborhood=_neighborhood_by_tokens(tail, address_block),
            address_block=address_block,
            native_price=native_price,
            native_currency=native_currency,
            covered_m2=covered_m2,
            total_m2=total_m2,
            surface_kind=surface_kind,
            rooms=rooms,
        )

    # --- enumeration walk (theme-agnostic) ----------------------------------

    def _record_theme(self):
        """Persist the observed theme on the Site for visibility (best-effort).
        Detection stays per-run above, so this is never used for dispatch and a
        theme change is always re-detected — we only record what we saw."""
        theme = self.detected_theme
        site = self.site
        if not theme or not getattr(site, "pk", None):
            return
        cfg = dict(getattr(site, "site_config", None) or {})
        if cfg.get("tokko_theme") != theme:
            cfg["tokko_theme"] = theme
            site.site_config = cfg
            try:
                site.save(update_fields=["site_config"])
            except Exception:
                pass

    def _next_page_url(self, html):
        """The page's own ``a[rel=next]`` link, absolute; None when there is none.
        Raises ValueError for a link to another host (never followed)."""
        link = HTMLParser(html or "").css_first("a[rel=next]")
        href = (link.attributes.get("href") or "").strip() if link else ""
        if not href:
            return None
        url = urljoin(self.site.base_url, href)
        host = (urlsplit(url).hostname or "").removeprefix("www.")
        if host != (urlsplit(self.site.base_url).hostname or "").removeprefix("www."):
            raise ValueError(f"next-page link points off-site: {url}")
        return url

    def _catalog_page(self, body):
        rows = self.parse_cards(body)
        meta = {"theme": self.detected_theme, "large": len(body) > _MIN_PAGE_BYTES,
                "end": not rows and SENTINEL in body, "next": None, "offsite": False}
        if self.detected_theme == "d":
            try:
                meta["next"] = self._next_page_url(body)
            except ValueError:
                meta["offsite"] = True
        return rows, meta

    def _walk_next_links(self, meta, result, add):
        """Theme D enumeration: full pages linked by ``a[rel=next]`` (?page=N).
        Complete only when a page that parsed cards has no next link; anything
        else (HTTP error, a page with no cards, an off-site or repeated link,
        the page cap) stops incomplete so a partial crawl can never delist."""
        followed = set()
        page = 1
        while True:
            url = meta["next"]
            if meta["offsite"]:
                result.note = "next-page link points off-site"
                return result
            if url is None:
                result.complete = True
                return result
            if url in followed or page >= _MAX_PAGES:
                result.note = (f"next-page link repeats ({url})" if url in followed
                               else f"hit MAX_PAGES={_MAX_PAGES} safety bound")
                return result
            followed.add(url)
            page += 1
            resp = read_page(self, url, self._catalog_page)
            result.pages_fetched += 1
            if resp.status != 200:
                result.note = f"page {page} returned HTTP {resp.status}"
                return result
            cards = resp.rows
            if not cards:
                result.anomaly = True
                result.note = f"page {page}: 200 but no cards parsed"
                return result
            add(cards)
            meta = resp.meta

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
        resp = read_page(self, urljoin(base, self.category_path), self._catalog_page)
        result.pages_fetched += 1
        if resp.status != 200:
            result.note = f"page 1 returned HTTP {resp.status}"
            return result
        self.detected_theme = resp.meta["theme"]
        page1_cards = resp.rows
        if not page1_cards and resp.meta["large"]:
            # 200 + substantial body but nothing parsed -> template changed.
            result.anomaly = True
            result.note = "page 1: HTTP 200 + substantial body but no cards parsed"
            return result
        # Detected a theme and got cards, but they're degenerate (no core
        # fields) -> a parse mismatch, still a breakage, not a silent success.
        if page1_cards and not any(c.has_core_fields() for c in page1_cards):
            result.anomaly = True
            result.note = (f"page 1: theme '{self.detected_theme}' matched "
                           f"{len(page1_cards)} cards but none had core fields")
            return result
        self._record_theme()
        add(page1_cards)
        if self.detected_theme == "d":
            return self._walk_next_links(resp.meta, result, add)

        # subsequent pages = AJAX fragments, until the sentinel fragment
        page = 2
        while page <= _MAX_PAGES:
            url = self._page_url(base, page)
            resp = read_page(self, url, self._catalog_page)
            result.pages_fetched += 1
            if resp.status != 200:
                result.note = f"page {page} returned HTTP {resp.status}"
                return result
            if resp.meta["end"]:
                result.complete = True
                return result
            cards = resp.rows
            if not cards:
                # 200 + body, no sentinel, no cards -> structure changed
                result.anomaly = True
                result.note = f"page {page}: 200 but no cards and no end sentinel"
                return result
            add(cards)
            page += 1

        result.note = f"hit MAX_PAGES={_MAX_PAGES} safety bound"
        return result
