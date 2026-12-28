"""Rung 3b: synthesize a SiteConfig for an unknown site with no example needed.

Wrapper induction (induction.py) learns selectors from one card plus its known
values. This goes a step further for pages nobody has labelled: it *finds*
the listing cards (the repeated element that carries a price and a link),
infers a selector per field from what the text looks like (price, m², rooms,
property type, neighborhood, address), then **validates** every candidate by
parsing the page with the real GenericConfigAdapter and scoring the result.
The best-scoring spec wins; nothing below the quality bar is proposed.

Output is a plain GenericConfigAdapter spec (deterministic CSS selectors), so
runtime crawling never involves heuristics or an LLM, and a synthesized spec
is enabled only after it passes the objective quality gates (services/site_quality) and
then runs on probation, instead of waiting for a human (Issue #108; unknown platforms were
never auto-enabled before).

Pure functions on HTML strings; fetching lives in ``synthesize_site``.
"""
import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from types import SimpleNamespace
from urllib.parse import urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from ..fetch.exceptions import CrawlBudgetExceeded
from ..models import Operation
from ..normalize import KNOWN_NEIGHBORHOODS
from ..platforms.generic import GenericConfigAdapter, _extract

PRICE_RE = re.compile(
    r"(U\$S|USD|US\$|u\$s|\$)\s*\d{1,3}(?:[.\s]\d{3})+|(U\$S|USD|US\$)\s*\d{4,}"
    r"|(U\$S|USD|US\$|U\$D)\s*\d{1,3}(?:,\d{3})+", re.I)
# "USD 215,000": comma as the thousands separator (international style), not decimals.
_INTL_PRICE_RE = re.compile(r"\d,\d{3}\b")
_AR_PRICE_RE = re.compile(r"\d\.\d{3}\b")
M2_RE = re.compile(r"(?:\d+(?:[.,]\d+)?\s*(?:m²|m2|mts2?|metros)|mts?\.?\s*\d+(?:[.,]\d+)?\b)", re.I)
ROOMS_RE = re.compile(r"(\d+)\s*(amb|ambientes?|dorm|dormitorios?)\b", re.I)
TYPE_WORDS = ("Departamento", "Depto", "Casa", "PH", "Dúplex", "Duplex", "Triplex", "Monoambiente",
              "Local", "Oficina", "Terreno", "Lote", "Cochera", "Galpón", "Quinta", "Loft")
TYPE_RE = re.compile(r"\b(" + "|".join(TYPE_WORDS) + r")\b", re.I)
ADDRESS_RE = re.compile(r"^[A-ZÁÉÍÓÚÑ][\wÁÉÍÓÚÑáéíóúñ.' ]{2,40}\s(al\s)?\d{2,5}\b")
OPERATION_RE = re.compile(r"\b(venta|alquiler|alquiler temporario)\b", re.I)
NEIGHBORHOODS = KNOWN_NEIGHBORHOODS  # kept for importers of the old name
NB_RE = re.compile(r"\b(" + "|".join(sorted(map(re.escape, NEIGHBORHOODS), key=len, reverse=True)) + r")\b", re.I)
_CLASS_OK = re.compile(r"^[A-Za-z_][\w-]*$")
_BAD_HREF = re.compile(r"^(#|javascript:|mailto:|tel:|https?://(wa\.me|api\.whatsapp|www\.facebook|twitter|instagram))",
                       re.I)
MIN_CARDS = 3


def _text(node):
    return " ".join((node.text(separator=" ", strip=True) or "").split())


def _sig(node):
    """CSS for a node: tag + its first CSS-safe class (or just the tag)."""
    for cls in (node.attributes.get("class") or "").split():
        if _CLASS_OK.match(cls):
            return f"{node.tag}.{cls}"
    return node.tag


def _sigs(node):
    """Selector variants for a possible card: its own ``tag.class`` and, for
    class-less or generic elements (``li``, ``a``), ``parent > tag``."""
    own = _sig(node)
    out = [own]
    if node.parent is not None and node.parent.tag not in ("body", "html"):
        out.append(f"{_sig(node.parent)} > {own}")
    return out


PRICE_HINT = re.compile(r"price|precio|valor|importe", re.I)
SIZE_HINT = re.compile(r"size|area|superficie|metros|m2|mts", re.I)
ROOMS_HINT = re.compile(r"rooms|bed|dorm|ambiente", re.I)
NUMBER = re.compile(r"^\s*\d+(?:[.,]\d+)?\s*$")
BARE_AMOUNT = re.compile(r"\b\d{2,3}(?:\.\d{3})+\b")


def _price_nodes(root):
    """Price elements: currency + amount together, or (when a site splits the
    currency off) a bare amount in an element whose class says price/precio."""
    # Prices in table and title anchors often share a node with the full listing
    # address. Keep those cards discoverable while still excluding whole-page
    # wrappers below this generous but finite limit.
    nodes = _minimal_matches(root, PRICE_RE, max_len=240)
    if nodes:
        return nodes
    return [n for n in _minimal_matches(root, BARE_AMOUNT)
            if PRICE_HINT.search(n.attributes.get("class") or "")
            or (n.parent is not None and PRICE_HINT.search(n.parent.attributes.get("class") or ""))]


def _minimal_matches(root, regex, max_len=80):
    """Smallest elements whose text matches ``regex``: a matching element that
    contains another matching element is dropped in favour of the inner one."""
    matches = []
    for node in root.css("*"):
        if node.tag in ("script", "style", "noscript"):
            continue
        text = _text(node)
        if text and len(text) <= max_len and regex.search(text):
            matches.append(node)
    ids = {n.mem_id for n in matches}
    has_inner = set()
    for node in matches:
        parent = node.parent
        while parent is not None:
            if parent.mem_id in ids:
                has_inner.add(parent.mem_id)
            parent = parent.parent
    return [n for n in matches if n.mem_id not in has_inner]


def card_candidates(html):
    """Selectors of repeated elements that each hold exactly one price."""
    tree = HTMLParser(html or "")
    prices = _price_nodes(tree.body or tree.root)
    counts = Counter()
    for p in prices:
        node, depth = p.parent, 0
        while node is not None and node.tag not in ("body", "html") and depth < 10:
            for sig in _sigs(node):
                counts[sig] += 1
            node, depth = node.parent, depth + 1
    out = []
    for sel, _ in counts.most_common(40):
        try:
            elems = tree.css(sel)
        except Exception:  # selector selectolax can't parse
            continue
        if len(elems) < MIN_CARDS:
            continue
        with_one_price = sum(1 for e in elems if len(_price_nodes(e)) == 1
                             and (e.tag == "a" or e.css_first("a[href]") is not None))
        if with_one_price >= MIN_CARDS and with_one_price >= 0.6 * len(elems):
            out.append(sel)
    return out


def _field_selector(cards, regex, max_len=80):
    """The relative selector whose text matches ``regex`` in most cards."""
    votes = Counter()
    for card in cards:
        seen = set()
        for node in _minimal_matches(card, regex, max_len):
            sel = _sig(node)
            if sel not in seen:
                seen.add(sel)
                votes[sel] += 1
    need = max(2, 0.5 * len(cards))
    for sel, _ in votes.most_common(5):
        first = sum(1 for c in cards if (n := c.css_first(sel)) is not None and regex.search(_text(n)))
        if first >= need:
            return sel, False
        anywhere = sum(1 for c in cards if any(regex.search(_text(n)) for n in c.css(sel)))
        if anywhere >= need:
            return sel, True     # needs "first element that matches" extraction
    return None, False


def _link_field(cards):
    """(field spec for canonical_url, spec for publication_id) or (None, None)."""
    if all(c.tag == "a" and c.attributes.get("href") for c in cards):
        url = {"source": "card_attr", "attr": "href", "absolute_url": True}
        hrefs = [c.attributes["href"] for c in cards]
    else:
        selectors = Counter(_sig(a) for card in cards for a in card.css("a[href]")
                            if not _BAD_HREF.match(a.attributes.get("href") or ""))
        if not selectors:
            return None, None
        best = None
        for sel, frequency in selectors.items():
            if frequency < max(2, 0.5 * len(cards)):
                continue
            max_nth = max((len(card.css(sel)) for card in cards), default=0)
            for nth in range(max_nth):
                hrefs = []
                for card in cards:
                    nodes = card.css(sel)
                    href = nodes[nth].attributes.get("href", "") if nth < len(nodes) else ""
                    hrefs.append(href if href and not _BAD_HREF.match(href) else "")
                present = [href for href in hrefs if href]
                coverage = len(present) / len(cards)
                if coverage < 0.9:
                    continue
                regex = _best_id_regex(present)
                ids = [m.group(1) for href in present if (m := re.search(regex, href))]
                uniqueness = len(set(ids)) / len(cards) if ids else 0
                score = (coverage, uniqueness, _specificity(sel), -nth)
                if best is None or score > best[0]:
                    best = (score, sel, nth, hrefs)
        if best is None:
            return None, None
        _, sel, nth, hrefs = best
        url = {"source": "selector_attr", "selector": sel, "attr": "href", "absolute_url": True}
        if nth:
            url["nth"] = nth
    regex = _best_id_regex([href for href in hrefs if href])
    pub = {k: v for k, v in url.items() if k != "absolute_url"} | {"regex": regex}
    return url, pub


# Ways a listing id tends to sit in a detail URL, most specific first. The one
# that is present and unique across the sample cards wins (a street number
# like ".../Monroe-al-5100" must not be mistaken for the id).
_ID_PATTERNS = (
    r"(\d{5,})",                             # first long number (typical listing ids)
    r"(\d{3,})(?!.*\d{3,})",                 # last number of 3+ digits
    r"(?:id|codigo|cod|ref)=([\w-]+)",        # ?id=... style
    r"([^/?#]+)/?(?:[?#].*)?$",               # last path segment (slug)
    r"^(?:https?://[^/]+)?(/[^?#]*)",          # the whole path
)


def _best_id_regex(hrefs):
    best, best_unique = _ID_PATTERNS[-1], -1.0
    for pattern in _ID_PATTERNS:
        values = [m.group(1) for h in hrefs if (m := re.search(pattern, h or ""))]
        if len(values) < len(hrefs):
            continue  # must be present in every card
        unique = len(set(values)) / len(values) if values else 0
        if unique > best_unique + 1e-9:
            best, best_unique = pattern, unique
        if unique == 1.0:
            break  # most specific pattern that is fully unique
    return best


def _class_hint_selector(cards, hint):
    """A ``tag.class`` whose class names say what it is (``size``, ``rooms``)
    and whose text is just a number: for sites that put the unit in an icon."""
    votes = Counter()
    for card in cards:
        for node in card.css("*"):
            classes = node.attributes.get("class") or ""
            if hint.search(classes) and NUMBER.match(_text(node) or "x"):
                votes[_sig(node)] += 1
                break
    if votes:
        sel, n = votes.most_common(1)[0]
        if n >= max(2, 0.5 * len(cards)):
            return sel
    return None


def spec_for_cards(html, card_selector, index_url="/", operation="sale"):
    """Infer a full spec for one card selector (or None when unusable)."""
    tree = HTMLParser(html or "")
    cards = tree.css(card_selector)[:12]
    if len(cards) < MIN_CARDS:
        return None
    url, pub = _link_field(cards)
    price_sel, price_match = _field_selector(cards, PRICE_RE)
    split_currency = price_sel is None
    if price_sel is None:  # currency split off: take the price-classed amount
        votes = Counter(_sig(n) for card in cards for n in _price_nodes(card))
        price_sel = votes.most_common(1)[0][0] if votes else None
    if not (url and price_sel):
        return None
    def text_field(sel, needs_match, regex):
        if needs_match:
            return {"source": "selector_text_match", "selector": sel, "match": regex.pattern}
        return {"source": "selector_text", "selector": sel}

    sample = " ".join(_text(n) for card in cards for n in _price_nodes(card))
    price_transform = ("price_amount_intl" if _INTL_PRICE_RE.search(sample) and not _AR_PRICE_RE.search(sample)
                       else "price_amount")
    fields = {
        "publication_id": pub,
        "canonical_url": url,
        "price": {**text_field(price_sel, price_match, PRICE_RE), "transform": price_transform},
        "currency": {**text_field(price_sel, price_match, PRICE_RE), "transform": "currency"},
        "surface_kind": {"source": "const", "value": "total"},
    }
    optional = {
        "surface_m2": (M2_RE, {"transform": "m2"}),
        "rooms": (ROOMS_RE, {"regex": r"(?i)(\d+)\s*(?:amb|dorm)", "transform": "first_int"}),
        "property_type": (TYPE_RE, {"regex": "(?i)" + TYPE_RE.pattern}),
        "neighborhood": (NB_RE, {"regex": "(?i)" + NB_RE.pattern, "transform": "neighborhood"}),
        "operation": (OPERATION_RE, {"transform": "operation"}),
    }
    for name, (regex, extra) in optional.items():
        sel, needs_match = _field_selector(cards, regex, max_len=240)
        if sel:
            fields[name] = {**text_field(sel, needs_match, regex), **extra}
    for name, hint, transform in (("surface_m2", SIZE_HINT, "m2"), ("rooms", ROOMS_HINT, "first_int")):
        if name not in fields and (sel := _class_hint_selector(cards, hint)):
            fields[name] = {"source": "selector_text", "selector": sel, "transform": transform}
    addr, needs_match = _field_selector(cards, ADDRESS_RE, max_len=60)
    if addr and addr not in (price_sel, fields.get("surface_m2", {}).get("selector")):
        fields["address_block"] = {**text_field(addr, needs_match, ADDRESS_RE), "transform": "strip"}
    # RealHomes puts the currency in the sale caption and the unit type
    # after the amount. Development cards advertise a project, not a unit.
    exclusions = {}
    if split_currency and price_sel == "h5.price" and all(
        card.css_first("h5.price small") is not None and card.css_first("figcaption") is not None
        for card in cards
    ):
        fields["currency"] = {"source": "selector_text", "selector": "figcaption", "transform": "currency"}
        fields["property_type"] = {"source": "selector_text", "selector": "h5.price small",
                                   "transform": "type_after_dash"}
        exclusions["skip_types"] = ["emprendimiento"]
    return {
        **exclusions,
        "source_type": "selectors",
        "enumeration": {"mode": "index_pages", "index_urls": [index_url], "operation": operation,
                        "pagination": detect_pagination(html, index_url)},
        "card_selector": card_selector,
        "fields": fields,
        "synthesized": True,
    }


_NEXT_LABEL = re.compile(r"^\W*(siguiente|pr[óo]xima?|next)\b|^\W*[›»>]+\W*$", re.I)


def detect_pagination(html, index_url):
    """{'type': 'query', 'param': ...} / {'type': 'page_path', ...} / none."""
    tree = HTMLParser(html or "")
    hrefs = [a.attributes.get("href") or "" for a in tree.css("a[href]")]
    # Later pages (or sites that only render prev/next) never link ?page=2: trust an explicit
    # "next" marker (rel=next or a Siguiente/Próxima label) pointing at a page-like URL.
    nexts = [n.attributes.get("href") or "" for n in tree.css("link[rel~=next][href], a[rel~=next][href]")]
    nexts += [a.attributes.get("href") or "" for a in tree.css("a[href]")
              if _NEXT_LABEL.search(a.text(strip=True) or "")]
    for href in nexts:
        m = re.search(r"[?&](page|pagina|pag|p)=(\d+)\b", href)
        if m:
            return {"type": "query", "param": m.group(1)}
        m = re.search(r"/(page|pagina)/\d+/?(\?|$)", href)
        if m:
            return {"type": "page_path", "pattern": m.group(1) + "/{n}/"}
    for href in hrefs:
        m = re.search(r"[?&](page|pagina|pag|p)=2\b", href)
        if m:
            return {"type": "query", "param": m.group(1)}
        if re.search(r"/(page|pagina)/2/?(\?|$)", href):
            word = re.search(r"/(page|pagina)/2", href).group(1)
            return {"type": "page_path", "pattern": word + "/{n}/"}
    # Zero-based counters ("?pageNum_x=0&...=1"): trusted only when the same page-like
    # param shows both 0 and 1, so page 1 is known to be 0.
    values = {}
    for href in hrefs:
        for k, v in re.findall(r"[?&]((?:page|pagina|pag|p|pageNum)\w*)=(\d+)\b", href):
            values.setdefault(k, set()).add(int(v))
    for k, vs in values.items():
        if 0 in vs and 1 in vs:
            return {"type": "query", "param": k, "first": 0}
    return {"type": "none"}


@dataclass
class Score:
    cards: int = 0
    price: float = 0.0
    url: float = 0.0
    unique: float = 0.0
    m2: float = 0.0
    kind: float = 0.0
    extra: float = 0.0   # rooms / neighborhood / address coverage
    sale: float = 1.0    # share of the listings that are not rentals
    value: float = 0.0
    listings: list = field(default_factory=list)

    @property
    def usable(self):
        return self.cards >= MIN_CARDS and self.price >= 0.6 and self.url >= 0.9 and self.unique == 1.0


def score_spec(html, spec, base_url="https://example.com"):
    """Parse ``html`` with the real adapter and grade the result 0..1-ish."""
    site = SimpleNamespace(base_url=base_url, platform="other")
    listings = GenericConfigAdapter(site, client=None, spec=spec).parse_cards(html)
    n = len(listings)
    if not n:
        return Score()

    def frac(pred):
        return sum(1 for pl in listings if pred(pl)) / n

    s = Score(cards=n, listings=listings,
              price=frac(lambda pl: pl.native_price is not None),
              url=frac(lambda pl: bool(pl.canonical_url)),
              unique=len({pl.publication_id for pl in listings}) / n,
              m2=frac(lambda pl: (pl.total_m2 or pl.covered_m2) is not None),
              kind=frac(lambda pl: bool(pl.property_type)),
              extra=(frac(lambda pl: pl.rooms is not None) + frac(lambda pl: bool(pl.neighborhood))
                     + frac(lambda pl: bool(pl.address_block))) / 3,
              sale=frac(lambda pl: pl.operation_type != Operation.RENT))
    # Weighted by the sale share: a sale-only filter ("/propiedades?operation[]=1") beats the mixed
    # catalog it filters, whose rentals (ARS prices) would fail the site gate (Issue #397).
    s.value = (0.35 * s.price + 0.2 * s.url + 0.2 * s.unique + 0.15 * s.m2 + 0.1 * s.kind
               + 0.1 * s.extra) * min(n, 40) / 40 * s.sale
    return s


def _specificity(selector):
    return selector.count(".") + selector.count(">")


_JSON_KEY_HINTS = (
    re.compile(r"^(?:href|url|link|canonicalurl|permalink)$", re.I),
    re.compile(r"(?:price|precio|valor|importe)", re.I),
    re.compile(r"(?:currency|moneda|divisa)", re.I),
    re.compile(r"(?:id|codigo|code|reference|referencia|slug)$", re.I),
    re.compile(r"(?:type|tipo|property)", re.I),
    re.compile(r"(?:neigh|barrio|zona|locality)", re.I),
    re.compile(r"(?:address|direccion|calle)", re.I),
    re.compile(r"(?:surface|superficie|area|metros)", re.I),
    re.compile(r"(?:rooms|ambientes|bedrooms|dormitorios)", re.I),
)


def _flatten(record, depth=3, prefix=""):
    """{"item": {"offers": {"price": 1}}} -> {"item.offers.price": 1} (schema.org nests everything)."""
    flat = {}
    for key, value in record.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict) and depth > 1:
            flat.update(_flatten(value, depth - 1, f"{name}."))
        elif not isinstance(value, (dict, list)):
            flat[name] = value
    return flat


def _last(key):
    return str(key).rsplit(".", 1)[-1]


def _json_arrays(value, path=(), flat=False):
    """Yield listing-like arrays from parsed JSON without executing page scripts. With ``flat`` (JSON-LD)
    the yielded records are flattened to dotted keys, which the generic adapter reads as is."""
    if isinstance(value, list):
        records = [item for item in value if isinstance(item, dict)]
        if flat:
            records = [_flatten(item) for item in records]
        if len(records) >= MIN_CARDS:
            keys = {key for item in records for key in item}
            hints = sum(bool(pattern.search(_last(key))) for pattern in _JSON_KEY_HINTS for key in keys)
            if hints >= 2:
                yield path, records, hints
        for index, item in enumerate(value):
            yield from _json_arrays(item, path + (str(index),), flat)
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _json_arrays(item, path + (str(key),), flat)


def _json_selector(script):
    attrs = script.attributes
    if (attrs.get("type") or "").lower() == "application/ld+json":
        return 'script[type="application/ld+json"]'
    for name in ("id", "data-page", "data-testid", "type"):
        value = attrs.get(name) or ""
        if value and re.fullmatch(r"[\w.-]+", value):
            return f'script[{name}="{value}"]'
    return 'script[type="application/json"]'


def _json_key(records, pattern):
    keys = set().union(*(record.keys() for record in records))
    choices = []
    for key in keys:
        values = [record.get(key) for record in records]
        coverage = sum(value is not None and value != "" for value in values) / len(records)
        if (coverage < 0.75 or _last(key).startswith("@")
                or not (pattern.search(str(key)) or pattern.search(_last(key)))):
            continue
        preferred = _last(key).lower() in {"href", "url", "precio", "price", "moneda", "currency"}
        choices.append((coverage, preferred, str(key)))
    return max(choices, default=(0, False, None))[2]


def _json_field(key, transform=None, regex=None):
    field = {"source": "json", "key": str(key)}
    if regex:
        field["regex"] = regex
    if transform:
        field["transform"] = transform
    return field


def _structured_candidates(html, index_url, base_url):
    tree = HTMLParser(html or "")
    best = (None, Score())
    for script in tree.css("script"):
        attrs = script.attributes
        has_json_type = attrs.get("type", "").lower() == "application/json"
        ld = attrs.get("type", "").lower() == "application/ld+json"
        known_json_script = "data-page" in attrs or attrs.get("id") == "__NEXT_DATA__"
        if not has_json_type and not known_json_script and not ld:
            continue
        try:
            data = json.loads(script.text() or "")
        except (TypeError, ValueError):
            continue
        arrays = sorted(_json_arrays(data, flat=ld), key=lambda item: (item[2], min(len(item[1]), 100)), reverse=True)
        for path, records, _ in arrays:
            url_key = _json_key(records, re.compile(r"^(?:href|url|link|canonical_url|canonicalurl|permalink)$", re.I))
            price_key = _json_key(records, re.compile(r"(?:price|precio|valor|importe)", re.I))
            if not url_key or not price_key:
                continue
            hrefs = [str(record.get(url_key) or "") for record in records]
            id_pattern = re.compile(r"^(?:id|codigo|code|reference|referencia|slug|publication_id)$", re.I)
            id_key = _json_key(records, id_pattern)
            ids = [str(record.get(id_key) or "") for record in records] if id_key else []
            id_regex = _best_id_regex(hrefs)
            if not id_key or len(set(ids)) != len(records):
                ids_by_url = [re.search(id_regex, href) for href in hrefs]
                if all(ids_by_url):
                    id_field = _json_field(url_key, regex=id_regex)
                elif id_key:
                    id_field = _json_field(id_key)
                else:
                    continue
            else:
                id_field = _json_field(id_key)
            fields = {
                "publication_id": id_field,
                "canonical_url": _json_field(url_key),
                # JSON-LD numbers are plain decimals ("210000.5"), not the AR "210.000" text form.
                "price": _json_field(price_key, "price_amount_intl" if ld else "price_amount"),
                "surface_kind": {"source": "const", "value": "total"},
            }
            currency_key = _json_key(records, re.compile(r"(?:currency|moneda|divisa)", re.I))
            if currency_key:
                fields["currency"] = _json_field(currency_key, "currency_word" if ld else "currency")
            else:
                fields["currency"] = _json_field(price_key, "currency")
            for name, pattern, transform in (
                ("operation", r"(?:operation|operacion)", "operation"),
                ("property_type", r"(?:property_type|tipo|type)", "strip"),
                ("neighborhood", r"(?:neighbou?rhood|barrio|zona|locality)", "neighborhood"),
                ("address_block", r"(?:address|direccion|calle)", "strip"),
                ("surface_m2", r"(?:surface|superficie|area|metros|floorsize)", "m2"),
                ("rooms", r"(?:rooms|ambientes|bedrooms|dormitorios)", "first_int"),
            ):
                key = _json_key(records, re.compile(pattern, re.I))
                if key:
                    fields[name] = _json_field(key, transform)
            spec = {
                "source_type": "structured",
                "enumeration": {"mode": "index_pages", "index_urls": [index_url], "operation": "sale",
                                "pagination": _json_pagination(data, html)},
                "json": {"selector": _json_selector(script), "path": ".".join(path)},
                "fields": fields,
                "synthesized": True,
            }
            score = score_spec(html, spec, base_url)
            if score.usable and (best[0] is None or score.value > best[1].value):
                best = (spec, score)
    return best


def _json_pagination(data, html):
    pagination = detect_pagination(html, "/")
    if pagination.get("type") != "none":
        return pagination
    def strings(value):
        if isinstance(value, dict):
            for child in value.values():
                yield from strings(child)
        elif isinstance(value, list):
            for child in value:
                yield from strings(child)
        elif isinstance(value, str):
            yield value
    for value in strings(data):
        match = re.search(r"[?&](page|pagina|pag|p)=2\b", value)
        if match:
            return {"type": "query", "param": match.group(1)}
    return {"type": "none"}


def synthesize(html, index_url="/", base_url="https://example.com"):
    """Best (spec, Score) for one catalog page, or (None, Score()) when nothing
    reaches the quality bar."""
    best, best_score = _structured_candidates(html, index_url, base_url)
    for sel in card_candidates(html):
        spec = spec_for_cards(html, sel, index_url=index_url)
        if spec is None:
            continue
        score = score_spec(html, spec, base_url)
        # On a tie prefer the more specific selector ("div.x > a" over "a").
        better = score.value > best_score.value + 1e-9 or (
            abs(score.value - best_score.value) <= 1e-9 and best is not None
            and _specificity(sel) > _specificity(best["card_selector"]))
        if score.usable and better:
            best, best_score = spec, score
    return best, best_score


CATALOG_HINTS = re.compile(r"(venta|comprar|propiedades|inmuebles|resultados|busqueda|búsqueda|listado)", re.I)


def catalog_links(html, base_url, limit=5, *, sales_only=False):
    """Likely catalog pages linked from a homepage, most promising first."""
    tree = HTMLParser(html or "")
    host = urlsplit(base_url).netloc.removeprefix("www.")
    scored = {}
    for a in tree.css("a[href]"):
        href = (a.attributes.get("href") or "").strip()
        if not href or _BAD_HREF.match(href):
            continue
        url = urljoin(base_url + "/", href)
        if urlsplit(url).netloc.removeprefix("www.") != host:
            continue
        text = f"{_text(a)} {href}"
        if sales_only:
            parts = urlsplit(url)
            if parts[:2] != urlsplit(base_url)[:2] or (parts.path in ("", "/") and not parts.query):
                continue
            if not re.search(r"\b(?:ventas?|comprar)\b", text, re.I) or _SITEMAP_NOISE.search(text):
                continue
        hits = len(CATALOG_HINTS.findall(text))
        if hits:
            bonus = 2 if re.search(r"venta|comprar", text, re.I) else 0
            scored[url] = max(scored.get(url, 0), hits + bonus)
    return [u for u, _ in sorted(scored.items(), key=lambda kv: -kv[1])][:limit]


MAX_SITEMAP_FETCHES = 4      # sitemap files requested per site (index + children)
MAX_SITEMAP_URLS = 500       # <loc> entries kept per site
MAX_SITEMAP_CATALOGS = 3     # catalog pages tried from the sitemap
_LOC_RE = re.compile(r"<loc>\s*(?:<!\[CDATA\[)?\s*([^<\s]+?)\s*(?:\]\]>)?\s*</loc>", re.I)
_SITEMAP_NOISE = re.compile(r"alquiler|temporari|rent|blog|noticia|news|contacto|nosotros|tasacion|tasación|"
                            r"vendidas?|reservad|emprendimiento|\.(?:jpe?g|png|webp|pdf)$", re.I)
_SITEMAP_SALE = re.compile(r"venta|comprar|propiedad|inmueble|departamento|casa|ph\b|lote|terreno", re.I)
_FICHA_TAIL = re.compile(r"(?:/|-)\d{3,}(?:[-\w]*)/?$|/(?:propiedad|inmueble|ficha|detalle)s?/[^/]+/?$", re.I)


def parse_sitemap(xml):
    """('index' | 'urlset', [loc, ...]) from a sitemap body. Regex only: no XML entity expansion."""
    text = xml or ""
    kind = "index" if re.search(r"<sitemapindex\b", text, re.I) else "urlset"
    return kind, _LOC_RE.findall(text)


def _sitemap_host_ok(url, base_url):
    return urlsplit(url).netloc.removeprefix("www.") == urlsplit(base_url).netloc.removeprefix("www.")


def sitemap_catalog_urls(client, base_url, limit=MAX_SITEMAP_CATALOGS):
    """Catalog pages discovered from sitemap.xml, most promising first.

    Reads the ``Sitemap:`` lines of robots.txt (falling back to /sitemap.xml), follows a sitemap
    index at most one level, and keeps a bounded number of same-host sale-looking URLs. Property
    pages (fichas) are not catalogs, so their parent path ("/venta/depto-123" -> "/venta") is
    proposed instead. Requests go through the robots-aware ``client`` (rate limit, honest UA).
    """
    robots = getattr(client, "robots", None)
    queue = [u for u in (getattr(robots, "sitemaps", None) or []) if _sitemap_host_ok(u, base_url)]
    queue = queue or [urljoin(base_url + "/", "/sitemap.xml")]
    locs, fetched = [], 0
    while queue and fetched < MAX_SITEMAP_FETCHES and len(locs) < MAX_SITEMAP_URLS:
        url = queue.pop(0)
        fetched += 1
        try:
            resp = client.get(url)
        except CrawlBudgetExceeded:
            raise
        except Exception:
            continue
        if resp.status_code != 200:
            continue
        kind, found = parse_sitemap(resp.text)
        found = [u for u in found if _sitemap_host_ok(u, base_url)]
        if kind == "index":
            # Child sitemaps that look like sale/property ones go first.
            found.sort(key=lambda u: (bool(_SITEMAP_NOISE.search(u)), not _SITEMAP_SALE.search(u)))
            queue.extend(u for u in found if not _SITEMAP_NOISE.search(u))
        else:
            locs.extend(found[:MAX_SITEMAP_URLS - len(locs)])
    scored = {}
    for url in locs:
        parts = urlsplit(url)
        if _SITEMAP_NOISE.search(parts.path) or not _SITEMAP_SALE.search(parts.path):
            continue
        path = parts.path.rstrip("/")
        if _FICHA_TAIL.search(path) and "/" in path.strip("/"):
            path = path.rsplit("/", 1)[0]       # ficha -> its parent catalog
            weight = 1
        elif path.count("/") <= 2:
            weight = 3                           # shallow hub page: "/venta", "/propiedades/venta"
        else:
            continue
        if path:
            cat = f"{parts.scheme}://{parts.netloc}{path}"
            scored[cat] = scored.get(cat, 0) + weight
    ranked = sorted(scored.items(), key=lambda kv: (-kv[1], len(kv[0])))
    return [u for u, _ in ranked if not _SITEMAP_NOISE.search(u)][:limit]


# Generic ways a detail page publishes what the catalog cards don't (Issue #395), most specific first.
# Type: a labelled fact ("Tipo de unidad : Departamento", ccaccia's ficha.aspx; the colon keeps a search
# form's "Tipo de propiedad" select out), then the page heading read for one type word (Desimone:
# "<h1>Paternal Departamento ZP-M-57017834 ...</h1>"). Surfaces: labelled facts ("Superficie cubierta
# propia : 54 m2", "Superficie total: 60 m²"); only read on a page fetched anyway or when cards lack them.
DETAIL_CANDIDATES = {
    "property_type": (
        {"source": "card_text",
         "regex": r"(?i)tipo\s+de\s+(?:propiedad|unidad|inmueble)\s*:\s*([^:]{1,40})",
         "transform": "property_type_label"},
        {"source": "selector_text", "selector": "h1", "transform": "infer_type"},
    ),
    "covered_m2": (
        {"source": "card_text", "regex": r"(?i)superficie\s+cubierta[^:\d]{0,25}:\s*([\d.,]+)\s*m",
         "transform": "m2"},
    ),
    "total_m2": (
        {"source": "card_text", "regex": r"(?i)superficie\s+total[^:\d]{0,25}:\s*([\d.,]+)\s*m",
         "transform": "m2"},
    ),
}
DETAIL_SAMPLE = 3          # detail pages fetched to choose the extractors (through the polite client)
DETAIL_MIN_KIND = 0.9      # card type coverage from which the type needs no detail fetch
DETAIL_MIN_M2 = 0.5        # card surface coverage from which surfaces need no detail fetch
DETAIL_MAX_PER_RUN = 60    # same cap as the reviewed specs: a backlog fills over a few runs


def _host(url):
    return (urlsplit(url).hostname or "").removeprefix("www.")


def detail_fetch_for(client, score, base_url, sample=DETAIL_SAMPLE):
    """A ``detail_fetch`` block for what the cards of ``score`` lack (type, surface), or None.

    Fetches up to ``sample`` detail pages (on the site's own host) of listings lacking it and keeps,
    per field, the first candidate extractor that reads it on at least two thirds of them. Whether
    the spec is good enough is still decided by the crawl and the quality gates, as for any
    synthesized spec; this only lets the crawl see what the detail page publishes."""
    need_type, need_m2 = score.kind < DETAIL_MIN_KIND, score.m2 < DETAIL_MIN_M2
    if not (need_type or need_m2):
        return None

    def lacking(pl):
        return ((need_type and not pl.property_type)
                or (need_m2 and pl.covered_m2 is None and pl.total_m2 is None))

    todo = [pl for pl in score.listings
            if lacking(pl) and pl.canonical_url and _host(pl.canonical_url) == _host(base_url)]
    bodies = []
    for pl in todo[:sample]:
        try:
            resp = client.get(pl.canonical_url)
        except CrawlBudgetExceeded:
            raise
        except Exception:
            continue
        body = HTMLParser(resp.text).body if resp.status_code == 200 and resp.text else None
        if body is not None:
            bodies.append(body)
    if not bodies:
        return None
    need = math.ceil(len(bodies) * 2 / 3)
    fields = {}
    for name, candidates in DETAIL_CANDIDATES.items():
        if name == "property_type" and not need_type:
            continue
        for fs in candidates:
            if sum(1 for body in bodies if _extract(body, fs, base_url)) >= need:
                fields[name] = dict(fs)
                break
    if "property_type" in fields:
        targets, any_ok = ["property_type"], False
    elif need_m2 and fields:
        targets, any_ok = [n for n in ("covered_m2", "total_m2") if n in fields], True
    else:
        return None
    return {"enabled": True, "only_if_missing": targets, "satisfied_by_any": any_ok,
            "max_per_run": DETAIL_MAX_PER_RUN, "fields": fields}


def synthesize_site(client, base_url, homepage_html, *, seeds=(), sales_only=False):
    """Try the homepage and its likely catalog pages; return (spec, Score, url).

    ``client`` is a robots-aware SiteClient (same politeness as crawling).
    """
    # A recognized adapter failed. Never substitute homepage highlights for a sale catalog.
    pages = [] if sales_only else [(base_url, homepage_html)]
    links = catalog_links(homepage_html, base_url, sales_only=sales_only)
    for url in dict.fromkeys([*seeds, *links]):
        try:
            resp = client.get(url)
        except CrawlBudgetExceeded:
            raise
        except Exception:
            continue
        if resp.status_code == 200:
            pages.append((url, resp.text))
    best = (None, Score(), None)
    tried = set()

    def consider(candidates):
        nonlocal best
        for url, html in candidates:
            tried.add(url.rstrip("/"))
            path = urlsplit(url)
            index = (path.path or "/") + (f"?{path.query}" if path.query else "")
            spec, score = synthesize(html, index_url=index, base_url=base_url)
            if spec and score.value > best[1].value:
                best = (spec, score, url)

    consider(pages)
    # No catalog found through links (or one without detectable pagination): ask sitemap.xml.
    pagination = (best[0] or {}).get("enumeration", {}).get("pagination", {})
    if not sales_only and pagination.get("type", "none") == "none":
        extra = []
        for url in sitemap_catalog_urls(client, base_url):
            if url.rstrip("/") in tried:
                continue
            try:
                resp = client.get(url)
            except CrawlBudgetExceeded:
                raise
            except Exception:
                continue
            if resp.status_code == 200:
                extra.append((url, resp.text))
        consider(extra)
    spec, score, _url = best
    if spec and score.listings and "detail_fetch" not in spec:
        detail = detail_fetch_for(client, score, base_url)
        if detail:
            spec["detail_fetch"] = detail
    return best
