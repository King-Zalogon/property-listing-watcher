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
is always reviewed by the user before it's enabled (unknown platforms are
never auto-enabled).

Pure functions on HTML strings; fetching lives in ``synthesize_site``.
"""
import re
from collections import Counter
from dataclasses import dataclass, field
from types import SimpleNamespace
from urllib.parse import urljoin, urlsplit

from selectolax.parser import HTMLParser

from ..platforms.generic import GenericConfigAdapter

PRICE_RE = re.compile(r"(U\$S|USD|US\$|u\$s|\$)\s*\d{1,3}(?:[.\s]\d{3})+|(U\$S|USD|US\$)\s*\d{4,}", re.I)
M2_RE = re.compile(r"\d+(?:[.,]\d+)?\s*(m²|m2|mts2?|metros)", re.I)
ROOMS_RE = re.compile(r"(\d+)\s*(amb|ambientes?|dorm|dormitorios?)\b", re.I)
TYPE_WORDS = ("Departamento", "Depto", "Casa", "PH", "Dúplex", "Duplex", "Triplex", "Monoambiente",
              "Local", "Oficina", "Terreno", "Lote", "Cochera", "Galpón", "Quinta", "Loft")
TYPE_RE = re.compile(r"\b(" + "|".join(TYPE_WORDS) + r")\b", re.I)
ADDRESS_RE = re.compile(r"^[A-ZÁÉÍÓÚÑ][\wÁÉÍÓÚÑáéíóúñ.' ]{2,40}\s(al\s)?\d{2,5}\b")
OPERATION_RE = re.compile(r"\b(venta|alquiler|alquiler temporario)\b", re.I)
# CABA barrios + nearby GBA localities: enough to spot the neighborhood line.
NEIGHBORHOODS = (
    "Agronomía", "Almagro", "Balvanera", "Barracas", "Belgrano", "Boedo", "Caballito", "Chacarita",
    "Coghlan", "Colegiales", "Constitución", "Flores", "Floresta", "La Boca", "La Paternal", "Liniers",
    "Mataderos", "Monte Castro", "Montserrat", "Nueva Pompeya", "Núñez", "Nuñez", "Palermo",
    "Parque Avellaneda", "Parque Chacabuco", "Parque Chas", "Parque Patricios", "Puerto Madero",
    "Recoleta", "Retiro", "Saavedra", "San Cristóbal", "San Nicolás", "San Telmo", "Vélez Sársfield",
    "Versalles", "Villa Crespo", "Villa del Parque", "Villa Devoto", "Villa General Mitre", "Villa Lugano",
    "Villa Luro", "Villa Ortúzar", "Villa Pueyrredón", "Villa Real", "Villa Riachuelo", "Villa Santa Rita",
    "Villa Soldati", "Villa Urquiza", "Vicente López", "Olivos", "Florida", "Martínez", "San Isidro",
)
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
    nodes = _minimal_matches(root, PRICE_RE)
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
        votes = Counter()
        for card in cards:
            for a in card.css("a[href]"):
                if not _BAD_HREF.match(a.attributes.get("href") or ""):
                    votes[_sig(a)] += 1
                    break
        if not votes:
            return None, None
        sel = votes.most_common(1)[0][0]
        url = {"source": "selector_attr", "selector": sel, "attr": "href", "absolute_url": True}
        hrefs = [(c.css_first(sel).attributes.get("href") if c.css_first(sel) else "") or "" for c in cards]
    regex = _best_id_regex(hrefs)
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
    if price_sel is None:  # currency split off: take the price-classed amount
        votes = Counter(_sig(n) for card in cards for n in _price_nodes(card))
        price_sel = votes.most_common(1)[0][0] if votes else None
    if not (url and price_sel):
        return None
    def text_field(sel, needs_match, regex):
        if needs_match:
            return {"source": "selector_text_match", "selector": sel, "match": regex.pattern}
        return {"source": "selector_text", "selector": sel}

    fields = {
        "publication_id": pub,
        "canonical_url": url,
        "price": {**text_field(price_sel, price_match, PRICE_RE), "transform": "price_amount"},
        "currency": {**text_field(price_sel, price_match, PRICE_RE), "transform": "currency"},
        "surface_kind": {"source": "const", "value": "total"},
    }
    optional = {
        "surface_m2": (M2_RE, {"transform": "m2", "regex": r"(?i)(\d+(?:[.,]\d+)?)\s*(?:m²|m2|mts|metros)"}),
        "rooms": (ROOMS_RE, {"regex": r"(?i)(\d+)\s*(?:amb|dorm)", "transform": "first_int"}),
        "property_type": (TYPE_RE, {"regex": "(?i)" + TYPE_RE.pattern}),
        "neighborhood": (NB_RE, {"regex": "(?i)" + NB_RE.pattern, "transform": "neighborhood"}),
        "operation": (OPERATION_RE, {"transform": "operation"}),
    }
    for name, (regex, extra) in optional.items():
        sel, needs_match = _field_selector(cards, regex, max_len=120)
        if sel:
            fields[name] = {**text_field(sel, needs_match, regex), **extra}
    for name, hint, transform in (("surface_m2", SIZE_HINT, "m2"), ("rooms", ROOMS_HINT, "first_int")):
        if name not in fields and (sel := _class_hint_selector(cards, hint)):
            fields[name] = {"source": "selector_text", "selector": sel, "transform": transform}
    addr, needs_match = _field_selector(cards, ADDRESS_RE, max_len=60)
    if addr and addr not in (price_sel, fields.get("surface_m2", {}).get("selector")):
        fields["address_block"] = {**text_field(addr, needs_match, ADDRESS_RE), "transform": "strip"}
    return {
        "source_type": "selectors",
        "enumeration": {"mode": "index_pages", "index_urls": [index_url], "operation": operation,
                        "pagination": detect_pagination(html, index_url)},
        "card_selector": card_selector,
        "fields": fields,
        "synthesized": True,
    }


def detect_pagination(html, index_url):
    """{'type': 'query', 'param': ...} / {'type': 'page_path', ...} / none."""
    tree = HTMLParser(html or "")
    hrefs = [a.attributes.get("href") or "" for a in tree.css("a[href]")]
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
    value: float = 0.0
    listings: list = field(default_factory=list)

    @property
    def usable(self):
        return self.cards >= MIN_CARDS and self.price >= 0.6 and self.url >= 0.9 and self.unique >= 0.9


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
                     + frac(lambda pl: bool(pl.address_block))) / 3)
    s.value = (0.35 * s.price + 0.2 * s.url + 0.2 * s.unique + 0.15 * s.m2 + 0.1 * s.kind
               + 0.1 * s.extra) * min(n, 40) / 40
    return s


def _specificity(selector):
    return selector.count(".") + selector.count(">")


def synthesize(html, index_url="/", base_url="https://example.com"):
    """Best (spec, Score) for one catalog page, or (None, Score()) when nothing
    reaches the quality bar."""
    best, best_score = None, Score()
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


def catalog_links(html, base_url, limit=5):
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
        hits = len(CATALOG_HINTS.findall(text))
        if hits:
            bonus = 2 if re.search(r"venta|comprar", text, re.I) else 0
            scored[url] = max(scored.get(url, 0), hits + bonus)
    return [u for u, _ in sorted(scored.items(), key=lambda kv: -kv[1])][:limit]


def synthesize_site(client, base_url, homepage_html):
    """Try the homepage and its likely catalog pages; return (spec, Score, url).

    ``client`` is a robots-aware SiteClient (same politeness as crawling).
    """
    pages = [(base_url, homepage_html)]
    for url in catalog_links(homepage_html, base_url):
        try:
            resp = client.get(url)
        except Exception:
            continue
        if resp.status_code == 200:
            pages.append((url, resp.text))
    best = (None, Score(), None)
    for url, html in pages:
        path = urlsplit(url)
        index = (path.path or "/") + (f"?{path.query}" if path.query else "")
        spec, score = synthesize(html, index_url=index, base_url=base_url)
        if spec and score.value > best[1].value:
            best = (spec, score, url)
    return best
