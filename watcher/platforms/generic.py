"""Config-driven adapter for non-platform (or preset) sites.

Reads a deterministic ``SiteConfig.spec`` (enumeration strategy + per-field
extraction rules) and yields the shared ``ParsedListing``. No model is ever
invoked at runtime — the spec is authored once (preset / induction / LLM) and
human-reviewed. Two runtime modes: ``selectors`` (CSS) and ``structured`` (a JSON document
embedded in the page: ``json.selector`` + ``json.path``, fields read with ``source: "json"``).
"""
import copy
import json
import re
from contextlib import nullcontext
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import httpx
from django.utils import timezone
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from ..fetch.fetcher import CrawlBudgetExceeded, RobotsDisallowed
from ..fetch.netguard import BlockedTarget
from ..geo.barrios import canonical_barrio, fold
from ..job_limits import JOB_INTERVAL
from ..normalize import (
    infer_property_type,
    normalize_neighborhood,
    normalize_operation,
    parse_m2,
    parse_price,
)
from .attributes import extract_attributes, photo_candidate
from .base import Adapter, CrawlResult, ParsedListing
from .catalog import digest, read_page

_MAX_PAGES = 50
_MIN_PAGE_BYTES = 5000


def _ends_catalog(status):
    """Whether a non-200 answer past page 1 means "no such page" (a client error such as 404, 410 or
    400) rather than a page the site would not serve right now: an auth wall or anti-bot (401, 403,
    407), a timeout or throttle (408, 429), a server error (5xx) or a non-200 success such as an
    empty 202 (Issue #398)."""
    return 400 <= status < 500 and status not in (401, 403, 407, 408, 429)


_GENERIC_CITIES = {"capital-federal", "buenos-aires", "gran-buenos-aires", "caba"}
# A JSON record's free-text keys (read for facts, never stored) and its bedroom counts (not ambientes).
_TEXT_KEYS = {"description", "descripcion", "title", "titulo", "characteristics", "typesofrooms"}
_BEDROOM_KEYS = {"dormitorios", "bedrooms"}
_AMBIENTES = re.compile(r"\bamb(?:ientes?)?\b|\bmono\s*ambiente", re.I)
# Images of the page's own look, not of the unit.
_DECORATIVE_IMAGE = re.compile(
    r"logo|icon|placeholder|sin[-_]?foto|no[-_]?(?:image|photo|foto)|/img/\w{1,2}\.png", re.I)
_INTL_NUM_RE = re.compile(r"[\d,.]+")


# --- field transforms (text -> typed value) ---------------------------------

def _t_price_amount(text):
    return parse_price(text)[0]


def _t_currency(text):
    return parse_price(text)[1]


def _t_price_amount_intl(text):
    """Like ``price_amount``, but ',' is the thousands separator (e.g. 'U$S
    132,000'), the international convention some sites use instead of the AR
    '.'-thousands one ``parse_price`` assumes. Never guess between the two —
    each site's card format is confirmed by inspection, not sniffed at runtime.
    """
    if not text:
        return None
    m = _INTL_NUM_RE.search(text)
    if not m:
        return None
    try:
        return Decimal(m.group(0).replace(",", ""))
    except InvalidOperation:
        return None


def _t_first_int(text):
    m = re.search(r"\d+", text or "")
    return int(m.group(0)) if m else None


def _t_operation(text):
    for word in re.split(r"[\s\-]+", text or ""):
        op = normalize_operation(word)
        if op:
            return op
    return ""


def _t_type_after_dash(text):
    if not text:
        return ""
    if "-" in text:
        text = text.split("-", 1)[1]
    return text.strip(" -").strip()


def _t_deslug(text):
    return (text or "").replace("-", " ").replace("_", " ").strip().title()


def _t_currency_word(text):
    """Like ``currency``, but also recognizes a spelled-out 'ARS' (no $ sign)."""
    low = (text or "").lower()
    if "usd" in low or "u$s" in low:
        return "USD"
    if "ars" in low:
        return "ARS"
    return _t_currency(text)


def _t_neighborhood_from_classes(class_str):
    cities = re.findall(r"property-city-([a-z0-9\-]+)", class_str or "")
    candidates = [c for c in cities if c not in _GENERIC_CITIES] or cities
    if not candidates:
        return ""
    return normalize_neighborhood(_t_deslug(candidates[0]))


def _t_deslug_neighborhood(text):
    return normalize_neighborhood(_t_deslug(text))


def _t_realhomes_address(text):
    """'3100, Ladines, Villa Pueyrredón, ...' -> 'Ladines 3100' (street + number).

    Degrades gracefully on malformed input rather than mangling it:
      * '3100, Ladines, ...'   -> 'Ladines 3100'
      * 'Echeverría, V. Urq.'  -> 'Echeverría'      (no number -> street only)
      * 'S/N, Echeverría, ...'  -> 'Echeverría'      (no usable number)
      * ''                      -> ''
    """
    parts = [p.strip() for p in (text or "").split(",") if p.strip()]
    if not parts:
        return ""
    first = parts[0]
    m = re.match(r"\d+", first)
    if m:
        street = parts[1] if len(parts) >= 2 else ""
        return f"{street} {m.group(0)}".strip()
    if first.lower() in ("s/n", "sn", "s.n.") or first.lower().startswith("sin n"):
        return parts[1] if len(parts) >= 2 else ""
    return first  # no number -> street name only (never concatenated/mangled)


# Tokko reference codes carry the property type in their two letters ("AP10481501" = apartment).
# Agencies on Tokko sometimes show only the code on their cards (Achaval Cornejo, 2026-10-10).
_TOKKO_TYPES = {"AP": "Departamento", "HO": "Casa", "PH": "PH", "LA": "Terreno", "OF": "Oficina",
                "LO": "Local", "GA": "Cochera"}


def _t_tokko_type_code(text):
    """The property type of the last Tokko reference code in ``text`` ("ABU72027 AP11104100" ->
    Departamento; a development prefix "A" may be glued on: "ALA10825973" -> Terreno), else ""."""
    codes = re.findall(r"\bA?([A-Z]{2})\d{5,}\b", text or "")
    return _TOKKO_TYPES.get(codes[-1], "") if codes else ""


# A published type label -> the normalized vocabulary (the names the Tokko adapter and the valuation
# use). Spanish and English (some CMSs serve an /en/ page). Longest label first; unknown -> "".
_TYPE_LABELS = (
    ("departamento", "Departamento"), ("depto", "Departamento"), ("monoambiente", "Departamento"),
    ("apartment", "Departamento"), ("flat", "Departamento"), ("duplex", "Departamento"),
    ("triplex", "Departamento"), ("loft", "Departamento"), ("semipiso", "Departamento"),
    ("piso", "Departamento"), ("ph", "PH"), ("casa", "Casa"), ("chalet", "Casa"), ("house", "Casa"),
    ("terreno", "Terreno"), ("lote", "Terreno"), ("land", "Terreno"), ("lot", "Terreno"),
    ("oficina", "Oficina"), ("office", "Oficina"), ("local", "Local"), ("store", "Local"),
    ("cochera", "Cochera"), ("garage", "Cochera"), ("parking", "Cochera"),
    ("galpon", "Galpón"), ("deposito", "Galpón"), ("warehouse", "Galpón"),
    ("quinta", "Quinta"), ("campo", "Campo"), ("consultorio", "Oficina"), ("edificio", "Edificio"),
)
_TYPE_LABELS = tuple(sorted(_TYPE_LABELS, key=lambda kv: -len(kv[0])))


def _t_property_type_label(text):
    """The normalized type of a published label at the start of ``text`` ("PH Operación: Venta" ->
    PH, "Departamento 3 ambientes" -> Departamento), else "": an unknown label is no type (Issue #297:
    never a default to pass the contract)."""
    first = re.match(r"[a-z]+", fold(text))
    if not first:
        return ""
    word = first.group(0)
    for label, name in _TYPE_LABELS:
        if word == label or (len(label) > 3 and word.startswith(label)):
            return name
    return ""


def _t_infer_type(text):
    """The one property type a free text names (a detail page's heading, "Paternal Departamento
    ZP-M-57017834 ..."), via ``infer_property_type``: "" when it names none or several."""
    return infer_property_type(text)


def _t_positive_int(text):
    """First integer, but 0 means "not filled in" (some CMSs send rooms: 0), so None."""
    return _t_first_int(text) or None


def _t_number(text):
    """A plain JSON number ("188", "45.125"), never the Argentine text form; 0 means "not filled in"."""
    try:
        value = Decimal(str(text).strip())
    except InvalidOperation:
        return None
    return value if value.is_finite() and value > 0 else None


def _t_tokko_location(text):
    """The barrio in Tokko's full location: "| Argentina | Capital Federal | Palermo | Las Cañitas |" ->
    Palermo; "| ... | Centro (Capital Federal) | Microcentro |" -> San Nicolás; outside CABA the most
    specific place ("| ... | Escobar | Garin |" -> Garin)."""
    parts = [part.strip() for part in (text or "").split("|") if part.strip()][1:]      # drop the country
    if len(parts) < 2:
        return ""
    if fold(parts[0]) != "capital federal":
        return parts[-1]
    return next((name for part in parts[1:] if (name := canonical_barrio(part))), parts[1])


_TRANSFORMS = {
    "number": _t_number,
    "tokko_location": _t_tokko_location,
    "positive_int": _t_positive_int,
    "tokko_type_code": _t_tokko_type_code,
    "property_type_label": _t_property_type_label,
    "infer_type": _t_infer_type,
    "price_amount": _t_price_amount,
    "price_amount_intl": _t_price_amount_intl,
    "currency": _t_currency,
    "currency_word": _t_currency_word,
    "m2": parse_m2,
    "first_int": _t_first_int,
    "operation": _t_operation,
    "type_after_dash": _t_type_after_dash,
    "deslug": _t_deslug,
    "deslug_neighborhood": _t_deslug_neighborhood,
    "neighborhood_from_classes": _t_neighborhood_from_classes,
    "realhomes_address": _t_realhomes_address,
    "strip": lambda t: (t or "").strip(),
    "neighborhood": normalize_neighborhood,
}


_FLIGHT_CHUNK = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')


def flight_records(html, key):
    """The objects a Next.js App Router page carries under ``key``. The page's data travels as text in
    ``self.__next_f.push([1,"..."])`` calls; it is decoded here, never executed (Issue #72)."""
    try:
        text = "".join(json.loads(chunk) for chunk in _FLIGHT_CHUNK.findall(html or ""))
    except ValueError:
        return []
    marker, records, at = f'"{key}":{{', [], 0
    while (at := text.find(marker, at)) >= 0:
        at += len(marker) - 1
        try:
            record, _ = json.JSONDecoder().raw_decode(text, at)
        except ValueError:
            continue
        records.append(record)
    return records


def _card_text(card):
    """The card's text with " | " between elements, so a number is never read with a neighbour's label
    ("Cant. Pisos 11 | Baños 1", "M² | Baños"). A small element holding one number and its label in
    separate children ("<li><label>Baños</label><span>1</span></li>") is added joined."""
    parts = [card.text(separator=" | ", strip=True)]
    for node in card.css("*"):
        text = " ".join(node.text(separator=" ", strip=True).split())
        if len(text) <= 40 and node.child is not None and len(re.findall(r"\d[\d.,]*", text)) == 1:
            parts.append(text)
    return " | ".join(parts)


def _select(card, selector, nth):
    """Nth match of ``selector`` within ``card`` (0-indexed; default 0 == css_first)."""
    nodes = card.css(selector)
    return nodes[nth] if 0 <= nth < len(nodes) else None


def _json_value(item, key):
    """``item[key]`` where ``key`` may be dotted ("meta.price", "files.0.url"); None when absent."""
    for part in key.split("."):
        if isinstance(item, list) and part.isdigit() and int(part) < len(item):
            item = item[int(part)]
        elif isinstance(item, dict) and part in item:
            item = item[part]
        else:
            return None
    return item


_PLACEHOLDER = re.compile(r"\{([^{}]+)\}")


def _fill_template(template, item):
    """"/{realEstate.slug}-{code}" -> "/antar-208". Any missing value makes the whole result empty
    (a half-built URL or address is worse than none)."""
    values = [_json_value(item, key) for key in _PLACEHOLDER.findall(template)]
    if any(v is None or v == "" for v in values):
        return ""
    return _PLACEHOLDER.sub(lambda m: str(_json_value(item, m.group(1))), template)


def _set_path(data, path, value):
    """data["options"]["page"] = value for path "options.page" (creating dicts on the way)."""
    *parents, last = path.split(".")
    for part in parents:
        data = data.setdefault(part, {})
    data[last] = value


def _detail_type(body):
    """A single listing heading or explicit fact, never free text from related cards."""
    headings = body.css("h1")
    heading = infer_property_type(headings[0].text(separator=" ", strip=True)) if len(headings) == 1 else ""
    labels = re.findall(r"(?i)\btipo\s+de\s+(?:propiedad|unidad|inmueble)\s*:\s*([a-záéíóúñ]+)"
                        r"(?!\w|\s*(?:/|(?:o|y)\b))", body.text(separator=" ", strip=True))
    known = dict(_TYPE_LABELS)
    types = {heading, *(known.get(fold(label), "") for label in labels)} - {""}
    return types.pop() if len(types) == 1 else ""


def _extract(card, fs, base_url):
    """Resolve one field spec against a card element (or, for embedded JSON, a dict)."""
    source = fs.get("source")
    if source == "detail_type":
        return _detail_type(card)
    if source == "const":
        return fs.get("value")
    raw = ""
    if source == "json":
        value = _json_value(card, fs["key"])
        raw = "" if value is None else str(value)
    elif source == "json_template":
        raw = _fill_template(fs["template"], card)
    elif source == "card_attr":
        raw = card.attributes.get(fs["attr"]) or ""
    elif source == "card_text":
        # For fields distinguishable only by regex over the whole card's text
        # (e.g. two visually-identical badges only one CSS class covers).
        raw = card.text(separator=" ", strip=True)
    elif source == "selector_text":
        node = _select(card, fs["selector"], fs.get("nth", 0))
        raw = node.text(separator=" ", strip=True) if node else ""
    elif source == "selector_text_match":
        # Several same-selector elements per card (e.g. "Ambientes: 3",
        # "Superficie: 63 m²"): take the first whose text matches `match`.
        pattern = re.compile(fs["match"], re.I)
        for node in card.css(fs["selector"]):
            text = node.text(separator=" ", strip=True)
            if pattern.search(text):
                raw = text
                break
    elif source == "selector_attr":
        node = _select(card, fs["selector"], fs.get("nth", 0))
        raw = (node.attributes.get(fs["attr"]) if node else "") or ""
    if "regex" in fs:
        m = re.search(fs["regex"], raw)
        raw = m.group(1) if m else ""
    transform = fs.get("transform")
    value = _TRANSFORMS[transform](raw) if transform else raw
    if fs.get("absolute_url") and value:
        value = urljoin(base_url, value)
    return value


class GenericConfigAdapter(Adapter):
    def __init__(self, site, client, spec=None):
        super().__init__(site, client)
        if spec is None:
            cfg = getattr(site, "config", None)
            spec = getattr(cfg, "spec", None) or {}
        from .site_specs import effective_spec

        self.spec = effective_spec(urlsplit(site.base_url).hostname, spec)
        self.platform = site.platform

    def _json_items(self, html):
        """Listing dicts from a JSON <script> embedded in the page (Inertia ``data-page``,
        ``__NEXT_DATA__``, ...): ``json.selector`` finds the script, ``json.path`` the array."""
        cfg = self.spec.get("json", {})
        if cfg.get("flight_key"):
            return flight_records(html, cfg["flight_key"])
        # Several scripts can match (JSON-LD pages carry an Organization block before the list):
        # the first one whose path resolves to an array wins.
        for node in HTMLParser(html or "").css(cfg.get("selector", "script[type='application/json']")):
            try:
                data = json.loads(node.text())
            except ValueError:
                continue
            for part in cfg.get("path", "").split("."):
                if not part:
                    continue
                if isinstance(data, dict):
                    data = data.get(part)
                elif isinstance(data, list) and part.isdigit() and int(part) < len(data):
                    data = data[int(part)]
                else:
                    data = None
            if isinstance(data, list):
                return [x for x in data if isinstance(x, dict)]
        return []

    def parse_cards(self, html):
        fields = self.spec.get("fields", {})
        skip = [s.lower() for s in self.spec.get("skip_types", [])]
        out = []
        if self.spec.get("source_type") == "structured" and self.spec.get("json"):
            cards = self._json_items(html)
        else:
            cards = HTMLParser(html or "").css(self.spec.get("card_selector", ""))
        for card in cards:
            if isinstance(card, dict) and not self.wanted(card):
                continue
            pl = self._build(card, fields)
            if pl is None:
                continue
            if skip and any(s in (pl.property_type or "").lower() for s in skip):
                continue  # developments / excluded types
            out.append(pl)
        return out

    def wanted(self, record):
        """Whether a JSON record passes the spec's ``require`` ({key: regex}), e.g. only sales."""
        return all(re.search(regex, str(_json_value(record, key) or ""))
                   for key, regex in self.spec.get("require", {}).items())

    @staticmethod
    def _inferred_type(card, url):
        """Fallback when the spec yields no type: URL slug, then the card text (memory only)."""
        text = card.text(deep=True) if hasattr(card, "text") else ""
        return infer_property_type(url, text)

    def _build(self, card, fields):
        def field(name):
            return _extract(card, fields[name], self.site.base_url) if name in fields else None

        pub = field("publication_id")
        if not pub:
            return None
        surface = field("surface_m2")
        kind = field("surface_kind") or "unknown"
        covered = field("covered_m2") or (surface if kind == "covered" else None)
        total = field("total_m2") or (surface if kind == "total" else None)
        price = field("price")
        const_currency = fields.get("currency", {}).get("source") == "const"
        operation = field("operation") or self.spec.get("enumeration", {}).get("operation", "")
        listing = ParsedListing(
            publication_id=str(pub),
            canonical_url=field("canonical_url") or "",
            operation_type=operation,
            property_type=field("property_type") or self._inferred_type(card, field("canonical_url")),
            neighborhood=field("neighborhood") or "",
            address_block=field("address_block") or "",
            native_price=price,
            # A constant currency belongs to a price; without one it would claim a price in dollars.
            native_currency=(field("currency") or "") if price is not None or not const_currency else "",
            covered_m2=covered,
            total_m2=total,
            surface_kind=kind,
            rooms=field("rooms"),
        )
        self._add_attributes(listing, card, field("main_photo_url") or "")
        return listing

    def _add_attributes(self, listing, card, photo=""):
        """The optional facts the card (or JSON record) already shows: baths, garage, expensas, age, photo
        URL... (Issue #449). Same extractor as Tokko and Pixel, no extra request; the text is read in memory
        and never kept. Whatever the spec reads wins."""
        core = ("covered_m2", "total_m2", "rooms")
        initial = {name: value for name in core if (value := getattr(listing, name)) not in (None, 0)}
        if isinstance(card, dict):
            text = " | ".join(str(value) for key, value in card.items()
                            if isinstance(value, str) and key.lower() in _TEXT_KEYS)
            structured = {key: value for key, value in card.items() if key.lower() not in _BEDROOM_KEYS}
        else:
            text, structured = _card_text(card), {}
            photo = next((url for image in card.css("img") if (url := photo_candidate(image))
                          and not _DECORATIVE_IMAGE.search(url)), "")
        values, sources = extract_attributes(
            structured=structured, text=text, base_url=self.site.base_url, photo_url=photo,
            initial=initial, initial_sources=dict.fromkeys(initial, "card"))
        if "rooms" not in initial and not _AMBIENTES.search(text):
            values.pop("rooms", None)      # "2 dormitorios" is not a count of ambientes
            sources.pop("rooms", None)
        for name, value in values.items():
            setattr(listing, name, value)
        if listing.surface_kind == "unknown":
            listing.surface_kind = "covered" if listing.covered_m2 else "total" if listing.total_m2 else "unknown"
        listing.attribute_sources = sources

    def _page_url(self, idx, pagination, page):
        url = urljoin(self.site.base_url, idx)
        if page == 1 or pagination.get("type") == "none":
            return url
        ptype = pagination.get("type")
        if ptype == "page_path":
            # The page segment goes before any query string: /x/?f=1 -> /x/page/2/?f=1
            path, sep, query = idx.partition("?")
            pattern = pagination.get("pattern", "page/{n}/")
            paged = path.rstrip("/") + "/" + pattern.format(n=page) + (sep + query if query else "")
            return urljoin(self.site.base_url, paged)
        if ptype == "query":
            param = pagination.get("param", "page")
            # "first" is the value of page 1 (0 for sites that count pages from 0).
            value = str(pagination.get("first", 1) + page - 1)
            parts = urlsplit(url)
            pairs = parse_qsl(parts.query, keep_blank_values=True)
            if any(k == param for k, _ in pairs):
                pairs = [(k, value if k == param else v) for k, v in pairs]  # replace in place
            else:
                pairs.append((param, value))
            return urlunsplit(parts._replace(query=urlencode(pairs)))
        return url

    def _catalog_page(self, body):
        return self.parse_cards(body), {"large": len(body) > _MIN_PAGE_BYTES}

    def _api_page(self, body):
        api = self.spec["api"]
        try:
            data = json.loads(body)
        except ValueError:
            return [], {"error": "the answer is not JSON"}
        items = _json_value(data, api["items_path"])
        if not isinstance(items, list):
            return [], {"error": f"no '{api['items_path']}' list in the answer"}
        meta = {"empty": not items}
        for key in ("total", "last_page"):
            path = api.get(key + "_path")
            if path:
                meta[key] = _json_value(data, path)
        fields = self.spec.get("fields", {})
        rows = [self._build(item, fields) for item in items if isinstance(item, dict)]
        return [row for row in rows if row is not None], meta

    def _crawl_api(self):
        """Enumerate a JSON search API, a page per request (Issue #93 POST, Issue #150 GET). Complete only
        when the unique ids collected match the API's own total (or its last page was reached)."""
        api = self.spec["api"]
        method = api.get("method", "POST").upper()
        if method not in ("GET", "POST"):
            raise ValueError(f"an api spec method must be GET or POST, not {method}")
        if method == "POST" and api.get("read_only") is not True:
            raise ValueError("an api spec must declare read_only: true (search queries that change nothing)")
        url = urljoin(self.site.base_url, api["url"])
        result = CrawlResult()
        seen, total, last, page = set(), None, None, 1
        while page <= _MAX_PAGES:
            if method == "GET":  # a plain GET with the page in the query string: robots-aware like any page
                query = {**api.get("query", {}), api["page_param"]: page}
                resp = read_page(self, f"{url}?{urlencode(query)}", self._api_page)
            else:
                body = copy.deepcopy(api.get("body", {}))
                _set_path(body, api["page_path"], page)
                resp = read_page(self, url, self._api_page, payload=body)
            result.pages_fetched += 1
            if resp.status != 200:
                result.note = f"{api['url']} page {page} -> HTTP {resp.status}"
                return result
            if "error" in resp.meta:
                result.anomaly = page == 1
                result.note = f"{api['url']} page {page}: {resp.meta['error']}"
                return result
            total = resp.meta.get("total")
            last = resp.meta.get("last_page")
            items = not resp.meta["empty"]
            new = 0
            for pl in resp.rows:
                if pl.publication_id not in seen:
                    seen.add(pl.publication_id)
                    result.listings.append(pl)
                    new += 1
            if not items or (last is not None and page >= int(last)):
                break
            if not new:
                break  # the API ignored the page number: nothing new
            page += 1
        if total is not None:
            result.complete = len(seen) >= int(total)
            if not result.complete:
                result.note = f"collected {len(seen)} of the {total} listings the API reports"
        else:
            result.complete = (not items) or (last is not None and page >= int(last))
        return result

    def crawl(self):
        if self.spec.get("api"):
            return self._crawl_api()
        if self.spec.get("enumeration", {}).get("mode") == "sitemap":
            from .sitemap import crawl

            return crawl(self)
        result = CrawlResult()
        seen = set()

        def add(cards):
            new = 0
            for c in cards:
                if c.publication_id not in seen:
                    seen.add(c.publication_id)
                    result.listings.append(c)
                    new += 1
            return new

        enum = self.spec.get("enumeration", {})
        pagination = enum.get("pagination", {"type": "none"})
        empty_indexes = 0
        holes = []
        for idx in enum.get("index_urls", []):
            page = 1
            while page <= _MAX_PAGES:
                url = self._page_url(idx, pagination, page)
                resp = read_page(self, url, self._catalog_page)
                result.pages_fetched += 1
                if resp.status != 200:
                    if page == 1:
                        result.note = f"{idx} page 1 -> HTTP {resp.status}"
                        return result
                    if _ends_catalog(resp.status):
                        break  # pagination exhausted
                    # Throttled, failing or challenged mid-catalog (dlaurenzano: page 7 of 12 -> 202
                    # with no body): the pages after it were never seen, so this is no complete
                    # enumeration and nothing may be delisted from it (Issue #398).
                    result.note = f"{idx} page {page} -> HTTP {resp.status}: rest of the catalog unseen"
                    return result
                cards = resp.rows
                substantial = resp.meta["large"]
                if not cards and substantial:
                    # A real page with no cards: a transient glitch, a hole in the site's
                    # pagination, or the true end. Retry once before believing it.
                    retry = self.client.get(url)
                    result.pages_fetched += 1
                    if retry.status_code != 200:
                        result.note = f"pagination retry returned HTTP {retry.status_code}"
                        return result
                    cards = self.parse_cards(retry.text)
                if not cards:
                    if page == 1 and substantial:
                        if enum.get("allow_empty_indexes"):
                            empty_indexes += 1  # a category with no listings (checked below)
                            break
                        result.anomaly = True
                        result.note = f"{idx}: HTTP 200 + substantial body but no cards"
                        return result
                    if page > 1 and substantial and pagination.get("type") != "none":
                        # Still empty: look one page ahead. Cards there mean this page is a hole
                        # (the site failed to render it), not the end of the catalog.
                        probe = self.client.get(self._page_url(idx, pagination, page + 1))
                        result.pages_fetched += 1
                        if probe.status_code != 200 and not _ends_catalog(probe.status_code):
                            result.note = f"pagination probe returned HTTP {probe.status_code}"
                            return result
                        ahead = self.parse_cards(probe.text) if probe.status_code == 200 else []
                        if ahead:
                            holes.append(f"{idx} page {page}")
                            if not add(ahead):
                                break
                            page += 2
                            continue
                    break  # empty page -> end of this index
                if not add(cards) and page > 1:
                    result.note = "pagination repeated a page without proving the end"
                    return result
                if pagination.get("type") == "none":
                    break
                page += 1
            else:
                result.note = "pagination safety bound reached"
                return result
        if empty_indexes and not result.listings:
            # Empty categories are fine on a multi-category site, but if *every* page came back
            # empty the template changed: still a breakage, never a clean (delisting) crawl.
            result.anomaly = True
            result.note = "every index page returned a substantial body with no cards"
            return result
        if holes:
            # Listings on the empty page(s) were never seen: not a complete enumeration, so
            # nothing may be delisted from this crawl.
            result.note = ("empty page(s) between non-empty ones, listings on them unseen: "
                           + "; ".join(holes))
        result.complete = not holes

        if not hasattr(self, "journal"):
            self.refresh_details(result)
        return result

    def refresh_details(self, result):
        """Optional work starts only after the catalog and any resume checks."""
        detail = self.spec.get("detail_fetch") or {}
        if not (result.complete and not result.anomaly and detail.get("enabled")):
            return
        limit = detail.get("max_per_run")
        cap = 60 if limit is None else min(60, max(0, int(limit)))
        fetcher = getattr(self.client, "fetcher", None)
        budget = getattr(fetcher, "optional_budget", None)
        with budget(300, cap) if budget else nullcontext():
            self._enrich(result.listings, detail, cap)

    def _enrich(self, listings, detail, cap):
        from ..models import DetailRefresh

        targets = detail.get("only_if_missing") or list(detail.get("fields", {}))
        fields = detail.get("fields", {})
        any_ok = detail.get("satisfied_by_any", False)
        now = timezone.now()
        self.detail_updates = {}
        stored = {}
        if getattr(self.site, "pk", None):
            stored = {r.listing.publication_id: r for r in
                      DetailRefresh.objects.filter(listing__site=self.site,
                                                   listing__publication_id__in=[p.publication_id for p in listings])
                      .select_related("listing")}
        todo = []
        for pl in listings:
            needed = [key for key in targets if not self._has_field(pl, key)]
            if not needed or (any_ok and len(needed) < len(targets)) or not pl.canonical_url:
                continue
            if detail.get("same_origin") and urlsplit(pl.canonical_url)[:2] != urlsplit(self.site.base_url)[:2]:
                continue
            version = digest([1, fields, targets, any_ok, detail.get("version"), pl.canonical_url])
            old = stored.get(pl.publication_id)
            if old and old.version == version:
                if old.last_success and now - old.last_success < timedelta(days=30):
                    for key, value in old.facts.items():
                        if key in ("covered_m2", "total_m2"):
                            value = Decimal(value)
                        self._apply_detail_field(pl, key, value)
                    pl.attribute_sources["detail_fetched"] = old.last_success.date().isoformat()
                still_missing = [key for key in targets if not self._has_field(pl, key)]
                if not still_missing or (any_ok and len(still_missing) < len(targets)):
                    continue
                if old.failures and now < old.retry_at:
                    continue
                failures = old.failures
            else:
                failures = 0
            todo.append((pl, version, failures, old))

        # First attempts before retries. Stable order preserves catalog recency.
        todo.sort(key=lambda entry: entry[3] is not None)
        for pl, version, failures, old in todo[:cap]:
            try:
                response = self.client.get(pl.canonical_url)
            except CrawlBudgetExceeded:
                break
            except (httpx.RequestError, RobotsDisallowed, BlockedTarget):
                response = None
            body = HTMLParser(response.text).body if response is not None and response.status_code == 200 else None
            facts = {}
            if body is not None:
                for key, spec in fields.items():
                    if self._has_field(pl, key):
                        continue
                    value = _extract(body, spec, self.site.base_url)
                    if value:
                        self._apply_detail_field(pl, key, value)
                        if self._has_field(pl, key):
                            facts[key] = str(getattr(pl, key))
            missing = [key for key in targets if not self._has_field(pl, key)]
            satisfied = not missing or (any_ok and len(missing) < len(targets))
            failures = 0 if satisfied else min(failures + 1, 6)
            delay = timedelta(days=30) if satisfied else JOB_INTERVAL
            previous = old if old and old.version == version else None
            last_success = previous.last_success if previous else None
            if facts:
                last_success = now
                pl.attribute_sources["detail_fetched"] = now.date().isoformat()
            if previous and previous.last_success and now - previous.last_success < timedelta(days=30):
                facts = {**previous.facts, **facts}
            self.detail_updates[pl.publication_id] = {
                "version": version, "last_success": last_success, "facts": facts,
                "missing": missing, "failures": failures, "retry_at": now + delay,
            }

    @staticmethod
    def _has_field(pl, name):
        return getattr(pl, name, None) not in (None, "")

    @staticmethod
    def _apply_detail_field(pl, name, value):
        if name == "address_block" and not pl.address_block:
            pl.address_block = value
        elif name == "covered_m2" and pl.covered_m2 is None:
            pl.covered_m2 = value
            if pl.surface_kind in ("", "unknown", "total"):
                pl.surface_kind = "covered"
        elif name == "property_type" and not pl.property_type:
            pl.property_type = value
        elif name == "total_m2" and pl.total_m2 is None:
            pl.total_m2 = value
            if pl.surface_kind in ("", "unknown") and pl.covered_m2 is None:
                pl.surface_kind = "total"
