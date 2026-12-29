"""Field normalization helpers.

Argentine number formats differ *by field* (kickstart / M1 Change #3):
  * prices use a dot as the THOUSANDS separator  -> "USD218.000" == 218000
  * m2 uses a dot as the DECIMAL separator       -> "47.46 m2"  == 47.46
so each has its own parser. Do not run one numeric cleaner over both.
"""
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

from .models import Currency, Operation

_NUM_RE = re.compile(r"[\d.,]+")

# Map location-name variants to one canonical neighborhood. Extensible; the
# v1 target is Villa Urquiza, which Hakim lists as both forms (kickstart §5).
NEIGHBORHOOD_ALIASES = {
    "villa urquiza": "Villa Urquiza",
    "urquiza r": "Villa Urquiza",
}

# CABA barrios + nearby GBA localities: enough to spot the neighborhood line.
KNOWN_NEIGHBORHOODS = (
    "Agronomía", "Almagro", "Balvanera", "Barracas", "Belgrano", "Boedo", "Caballito", "Chacarita",
    "Coghlan", "Colegiales", "Constitución", "Flores", "Floresta", "La Boca", "La Paternal", "Liniers",
    "Mataderos", "Monte Castro", "Montserrat", "Nueva Pompeya", "Núñez", "Nuñez", "Palermo",
    "Parque Avellaneda", "Parque Chacabuco", "Parque Chas", "Parque Patricios", "Puerto Madero",
    "Recoleta", "Retiro", "Saavedra", "San Cristóbal", "San Nicolás", "San Telmo", "Vélez Sársfield",
    "Versalles", "Villa Crespo", "Villa del Parque", "Villa Devoto", "Villa General Mitre", "Villa Lugano",
    "Villa Luro", "Villa Ortúzar", "Villa Pueyrredón", "Villa Real", "Villa Riachuelo", "Villa Santa Rita",
    "Villa Soldati", "Villa Urquiza", "Vicente López", "Olivos", "Florida", "Martínez", "San Isidro",
)

_OPERATION_MAP = {
    "venta": Operation.SALE,
    "ventas": Operation.SALE,
    "alquiler": Operation.RENT,
    "alquileres": Operation.RENT,
    "alquiler temporario": Operation.RENT,
}


def parse_price(text: str | None) -> tuple[Decimal | None, str]:
    """('USD218.000') -> (Decimal('218000'), 'USD'); '78,5K' -> (78500, '').

    Returns (None, cur) if no number. A trailing K is accepted for portal
    shorthand and is applied only to the amount, after Argentine separators are
    normalized.

    AR convention: '.' thousands, ',' decimal.
    """
    if not text:
        return None, ""
    currency: str
    low = text.lower()
    if re.search(r"usd|u\$s|u\$d|us\$|d[óo]lar", low):
        currency = Currency.USD
    elif "$" in text:
        currency = Currency.ARS
    else:
        currency = ""

    m = _NUM_RE.search(text)
    if not m:
        return None, currency
    raw = m.group(0).strip(".,")
    if not raw:
        return None, currency
    tail = text[m.end():]
    mult = 1
    # Bare lowercase "m" is meters in free text; only an uppercase "M" counts as millions.
    if re.match(r"\s*(millones|mill\b|mm\b)", tail, re.I) or re.match(r"\s*M\b", tail):
        mult = 1_000_000
    elif re.match(r"\s*[kK]\b", tail):
        mult = 1000
    if mult > 1 and re.fullmatch(r"\d+[.,]\d{1,2}", raw):
        num = raw.replace(",", ".")  # '78.5K' / '1,5 millones': the separator is a decimal point
    elif raw.count(",") > 1 and "." not in raw:
        num = raw.replace(",", "")  # '1,200,000': US-style thousands
    else:
        num = raw.replace(".", "").replace(",", ".")
    try:
        return Decimal(num) * mult, currency
    except InvalidOperation:
        return None, currency


_M2_UNIT_RE = re.compile(r"(?<![a-z])(?:mts?|m)[2²]", re.IGNORECASE)
# Two figures joined by a range/slash connector ("65 - 80 m²", "80 / cubierta 65"):
# which one is meant is ambiguous, so there is no value.
_M2_RANGE_RE = re.compile(
    r"\d[\d.,]*\s*(?:m(?:ts?|etros)?\.?)?\s*"
    r"(?:(?:-|–|—|/|\ba\b|\bal\b|\by\b|\bo\b)\s*\d|/\s*[a-záéíóú.]+\s+\d)",
    re.IGNORECASE,
)
_THOUSANDS_RE = re.compile(r"[1-9]\d{0,2}(?:\.\d{3})+")


def parse_m2(text: str | None) -> Decimal | None:
    """('47.46 m2') -> Decimal('47.46'). A dot followed by two digits (or one) is
    the decimal separator; dots that only group thousands ('1.200 m²') are dropped.
    Ranges and two-figure texts ('65 - 80 m²') are ambiguous and give None."""
    if not text:
        return None
    if _M2_RANGE_RE.search(_M2_UNIT_RE.sub(" ", text)):
        return None
    # Some catalog templates prefix the value with ``mts.``; the trailing dot
    # in that unit must not be mistaken for the numeric value itself.
    m = re.search(r"\d[\d.,]*", text)
    if not m:
        return None
    num = m.group(0)
    if _THOUSANDS_RE.fullmatch(num):
        num = num.replace(".", "")
    num = num.replace(",", ".")
    # Defensive: if several dots appear, treat only the last as decimal.
    if num.count(".") > 1:
        head, tail = num.rsplit(".", 1)
        num = head.replace(".", "") + "." + tail
    try:
        return Decimal(num)
    except InvalidOperation:
        return None


def compute_cost_per_m2(usd_price: Decimal | None, m2: Decimal | None) -> Decimal | None:
    """(usd_price, m2) -> Decimal|None: USD per m² of whichever surface ``m2``
    represents (Prompt #10b). Null if either input is missing or non-positive
    -- never divide by zero, never store a nonsense (negative/zero-denominator)
    value. Rounded to 2 decimal places so the stored field and the render-time
    derivation always agree.
    """
    if usd_price is None or m2 is None:
        return None
    if usd_price <= 0 or m2 <= 0:
        return None
    return (usd_price / m2).quantize(Decimal("0.01"))


_ROOMS_LABEL_RE = re.compile(
    r"\s*(?:ph\s+)?(?:(\d+)\s*amb(?:ientes?)?\.?|mono\s*ambientes?)\s*", re.IGNORECASE
)


def parse_rooms(text: str | None) -> int | None:
    """Pure integer -> int; also '2 amb.', '3 ambientes', 'PH 3 amb' and
    'monoambiente' (= 1). Else None (expensas '$ 60.000', 'Este', '2 dormitorios',
    ranges like '2 a 3 amb' yield None)."""
    if not text:
        return None
    m = re.fullmatch(r"\s*(\d+)\s*", text)
    if m:
        return int(m.group(1))
    m = _ROOMS_LABEL_RE.fullmatch(text)
    if m:
        return int(m.group(1)) if m.group(1) else 1
    return None


def normalize_neighborhood(raw: str | None) -> str:
    """Map a Tokko location string to a canonical neighborhood.

    Tokko renders either '{neighborhood}, {province}' (e.g. 'Villa Devoto,
    Capital Federal') or '{subzone}, {neighborhood}' (e.g. 'Urquiza R, Villa
    Urquiza'), so every comma-part is checked against the alias map.
    """
    if not raw:
        return ""
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    for part in parts:
        canonical = NEIGHBORHOOD_ALIASES.get(part.lower())
        if canonical:
            return canonical
    return parts[0] if parts else ""


def normalize_operation(raw: str | None) -> str:
    """'Venta' -> Operation.SALE; unknown -> '' ."""
    if not raw:
        return ""
    return _OPERATION_MAP.get(raw.strip().lower(), "")


_TYPE_PATTERNS = (
    ("Departamento", re.compile(
        r"\b(?:departamentos?|deptos?|dptos?|monoambientes?|semipisos?"
        r"|piso\s+de\s+\d+\s*(?:dorm|amb|hab)\w*"
        r"|ambientes?\s+en\s+(?:\d+\W{0,2}\s*)?piso)\b")),
    ("PH", re.compile(r"\bph\b")),
    ("Casa", re.compile(r"\bcasas?\b")),
    ("Local", re.compile(r"\blocal(?:es)?\b")),
    ("Oficina", re.compile(r"\boficinas?\b")),
    ("Terreno", re.compile(r"\b(?:terrenos?|lotes?)\b")),
    ("Galpón", re.compile(r"\b(?:galpon|galpones)\b")),
    # A garage is the type only when it leads the phrase: not "con cochera", not the
    # "Cocheras. 0" label some cards print for every listing.
    ("Cochera", re.compile(r"(?<!con )(?<!y )(?<!c/)(?<!\d )\bcocheras?\b(?!\.)")),
)


# One word a site uses for a type -> the shared vocabulary (Issue #448). Only words that always mean that
# type: "dúplex" is a flat for one agency and a house for another, so it stays as published.
_TYPE_WORDS = {
    "departamento": "Departamento", "depto": "Departamento", "dpto": "Departamento", "apartamento": "Departamento",
    "monoambiente": "Departamento", "semipiso": "Departamento", "piso": "Departamento", "loft": "Departamento",
    "ph": "PH", "casa": "Casa", "chalet": "Casa", "local": "Local", "oficina": "Oficina",
    "terreno": "Terreno", "lote": "Terreno", "loteo": "Terreno", "fraccion": "Terreno",
    "cochera": "Cochera", "garage": "Cochera", "garaje": "Cochera", "galpon": "Galpón",
    "quinta": "Quinta", "campo": "Campo", "edificio": "Edificio",
}
# Words that narrow a type without changing it ("Oficina Comercial", "Cochera Individual", "Casa en venta").
_TYPE_QUALIFIERS = {"comercial", "individual", "fija", "movil", "cubierta", "descubierta", "en", "venta"}
# Narrower than the type they belong to: a search for one of these must not widen to the whole type.
_SUBTYPE_WORDS = {"monoambiente", "semipiso", "piso", "loft", "chalet", "loteo", "fraccion"}


def _type_word(word: str) -> str:
    """``word`` in the singular when that is a known type ("locales" -> "local"), else unchanged."""
    for ending in ("", "s", "es"):
        stem = word.removesuffix(ending) if ending else word
        if stem in _TYPE_WORDS:
            return stem
    return word


def _type_words(label: str | None) -> list[str]:
    return [_type_word(w) for w in re.findall(r"[a-z0-9]+", _fold_accents(label or "").lower())]


def canonical_property_type(label: str | None) -> str:
    """The shared name of a published type label: "DEPTO", "Departamentos" -> "Departamento";
    "Terreno/Fracción/Loteo Terrenos" -> "Terreno".

    Every word must be a known type or qualifier and all types must agree; anything else ("Departamento
    tipo casa", "Casa quinta", "Fondo de comercio") is a type of its own and keeps its words, with only
    an all-caps or all-lowercase label re-cased."""
    text = " ".join((label or "").split())
    words = _type_words(text)
    found = {_TYPE_WORDS[w] for w in words if w in _TYPE_WORDS}
    if len(found) == 1 and all(w in _TYPE_WORDS or w in _TYPE_QUALIFIERS for w in words):
        return found.pop()
    return re.sub(r"\bph\b", "PH", text.capitalize(), flags=re.I) if text.isupper() or text.islower() else text


def is_studio(label: str | None) -> bool:
    return "monoambiente" in _type_words(label)


def type_spelling(entry: str) -> str:
    """The type a one-word search entry spells ("Deptos" -> "Departamento"), or "" when the entry is a
    narrower type ("Monoambiente") or a phrase, which only match a listing published that way."""
    words = _type_words(entry)
    return _TYPE_WORDS.get(words[0], "") if len(words) == 1 and words[0] not in _SUBTYPE_WORDS else ""


def infer_property_type(*texts: str | None) -> str:
    """Conservative fallback for sites that publish no type field.

    Reads title / URL / card text in memory only (never stored). Sources are tried in
    order; the first one with exactly one type wins, one with several stops the search
    (ambiguous) and one with none passes to the next. A garage mention alongside another
    type is ignored. Returns '' when there is no clear signal."""
    for raw in texts:
        if not raw:
            continue
        if raw.lower().startswith(("http://", "https://")):
            raw = urlsplit(raw).path
        text = _fold_accents(raw).lower().replace("-", " ").replace("_", " ")
        found = {name for name, rx in _TYPE_PATTERNS if rx.search(text)}
        if len(found) > 1:
            found.discard("Cochera")
        if len(found) == 1:
            return found.pop()
        if found:
            return ""
    return ""


def _fold_accents(text: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)
    )

# Whitelist of Argentine street-type / honorific tokens dropped ONLY when they
# lead the street name. Sources disagree on whether to include them ("Giribone"
# vs "Av. Giribone"; "Rómulo Naón" vs "Dr. Rómulo Naón"), so removing a *known*
# leading token makes keys comparable. We never drop an arbitrary first word, so
# "San Martín 1200" keeps "san" (-> "san martin 1200"), uncorrupted.
_STREET_TYPE_TOKENS = {
    "av", "avda", "avenida", "ave", "calle", "bv", "blvd", "bulevar", "boulevard",
    "diag", "diagonal", "pasaje", "pje", "dr", "dra", "gral", "sgto", "tte",
    "cnel", "pte", "presidente",
}

# "Lamarca al 4900" -> the "al" only links street to number; never a name.
_CONNECTOR_TOKENS = {"al"}

# Intersection / corner references ("Calle A y Calle B", "A esq. B"). These name
# no single house number, so they cannot be reduced to a comparable
# street+block. Rather than guess (and collide with other corners), we decline
# to key them — the same "cannot compare" stance the dedup surface-kind guard
# takes (Prompt #21). A standalone "y"/"esq"/"esquina" token triggers this.
_INTERSECTION_TOKENS = {"y", "esq", "esquina"}


def _is_name_token(t: str) -> bool:
    """A real street-name word: alphabetic, and not a connector or street-type."""
    return t.isalpha() and t not in _CONNECTOR_TOKENS and t not in _STREET_TYPE_TOKENS


def _tokens(text: str) -> list[str]:
    return re.sub(r"[.,;:º°#]", " ", text).split()


_MONTH_TOKENS = {
    "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
    "septiembre", "setiembre", "octubre", "noviembre", "diciembre",
}


def _is_year_in_street_name(tokens: list[str], i: int) -> bool:
    """True when tokens[i] is the year of a date-named street: "<month> de <year>"
    ("15 de Noviembre de 1889 2400", Issue #25). Deliberately that narrow: a bare
    4-digit number is far more often a real house number ("Mendoza 5235")."""
    return i >= 2 and tokens[i - 1] == "de" and tokens[i - 2] in _MONTH_TOKENS


def key_has_house_block(key: str | None) -> bool:
    """True when an ``address_block_key`` ends in a house-number block.

    The block is the key's last token, but only when it is a number that isn't
    the year of a "<month> de <year>" street name: the number-less
    "15 de Noviembre de 1889" keys to "15 de noviembre de 1889", whose trailing
    1889 is part of the name (Issue #65). Works on the key alone, so stale
    stored keys are judged the same way.
    """
    tokens = (key or "").split()
    return bool(tokens) and tokens[-1].isdigit() and not _is_year_in_street_name(tokens, len(tokens) - 1)


def _house_number_index(tokens: list[str]) -> int | None:
    """Index of the house number: the first digit-run AFTER a real street-name
    word (skipping the year of a "<month> de <year>" street name), or None."""
    seen_name = False
    for i, t in enumerate(tokens):
        if t.isdigit():
            if seen_name and not _is_year_in_street_name(tokens, i):
                return i
        elif _is_name_token(t):
            seen_name = True
    return None


def _primary_parts(s: str) -> list[str]:
    """The comma-separated parts of ``s`` that hold the street and house number.

    Usually just the first part: what follows a comma is a locality or postcode
    ("Bolivia 4333, C1419DTQ CABA"). Some agencies publish the street name
    inverted as "SURNAME, NAME, TITLE." ("VEGA, NICETO, CNEL. al 5800 1º",
    Issue #43), so the first part holds no house number and cutting there
    would key every listing on the street as plain "vega". When the first part
    has no house number, the name-only parts after it are kept up to the
    first part carrying a number (["vega", " niceto", " cnel al 5800 1"]).
    """
    parts = s.split(",")
    if _house_number_index(_tokens(parts[0])) is not None:
        return parts[:1]
    for i in range(1, len(parts)):
        tokens = _tokens(parts[i])
        if any(t.isdigit() for t in tokens):
            return parts[: i + 1]
        if not all(t.isalpha() for t in tokens):
            break  # e.g. a postcode like "c1414": not part of the street name
    return parts[:1]


def _primary_segment(s: str) -> str:
    """``_primary_parts`` re-joined into one string ("vega  niceto  cnel al 5800 1")."""
    return " ".join(_primary_parts(s))


def _prepare(raw: str) -> str:
    """Fold ``raw`` and cut the trailing cross-street clause.

    Everything from "e/" (entre) or " entre " onward is secondary context
    ("9 de Julio 3900, E/ S. del Estero y Santa Fé"). Commas are handled by
    _primary_parts.
    """
    s = _fold_accents(raw).lower()
    return re.split(r"\be/|\bentre\b", s, maxsplit=1)[0]


def address_block_key(raw: str | None) -> str:
    """Canonical cross-platform key for an address block.

    Accent-folds, drops a *known* leading street-type/honorific token and the
    trailing 'al' connector, then keeps the street name + the **house number**
    rounded down to its 100 block, so 'Giribone 2397', 'Av. Giribone 2350' and
    'AVENIDA GIRIBONE 2300' all collapse to 'giribone 2300'.

    The house number is the first number that FOLLOWS a real street-name word —
    not merely the first digit-run in the string. Argentine streets named after
    dates begin with a number ('25 de Mayo al 700', '11 de Septiembre 2800'), so
    the old "first digit" rule mistook the day for the house number, produced an
    empty street, and rounded the day to block 0 — collapsing every date-named
    street to a single degenerate key '0' that cross-matched all of them
    (Prompt #21). Now the leading day stays part of the street and 700/2800 are
    the numbers used.

    A comma normally starts a locality/postcode clause and is cut, except for
    street names published inverted ('VEGA, NICETO, CNEL. al 5800' ->
    'vega niceto cnel 5800', Issue #43); see _primary_parts.

    Returns '' (a "cannot compare" sentinel, never matched by dedup) for an
    empty address, an intersection/corner reference, or anything that reduces to
    no real street name. A street with no house number returns the bare street
    name, which dedup also refuses to compare.
    """
    if not raw:
        return ""
    tokens = _tokens(_primary_segment(_prepare(raw)))
    if not tokens:
        return ""
    # Intersection: no single street number -> decline (empty key).
    if any(t in _INTERSECTION_TOKENS for t in tokens):
        return ""

    house_idx = _house_number_index(tokens)
    number = tokens[house_idx] if house_idx is not None else ""

    street_tokens = tokens[:house_idx] if house_idx is not None else tokens
    while street_tokens and street_tokens[-1] in _CONNECTOR_TOKENS:  # trailing "al"
        street_tokens.pop()
    while street_tokens and street_tokens[0] in _STREET_TYPE_TOKENS:  # leading "av"/"calle"
        street_tokens.pop(0)

    # No real street name survived (number-only, connector-only, street-type
    # only) -> degenerate. Two unknowns are not evidence of sameness.
    if not any(_is_name_token(t) for t in street_tokens):
        return ""
    street = " ".join(street_tokens)
    if number:
        block = (int(number) // 100) * 100
        return f"{street} {block}"
    return street


def exact_house_number(raw: str | None) -> int | None:
    """The house number of ``raw`` as an int, only when it is precise; else None.

    Reads the same street/number parse as ``address_block_key`` so the two can't
    drift. Returns None ("can't tell") when:

    * there is no house number, or ``raw`` is empty or an intersection;
    * the number ends in ``00`` ("Monroe al 5600"): agencies round to the block,
      so it is an approximation, not a specific door;
    * the number comes from a later comma part that starts with the digits
      itself ("Monroe, Belgrano, 1428" / "Monroe, Belgrano, 3° piso"): that is a
      postcode or unit, not a house number. An inverted street ("VEGA, NICETO,
      CNEL. al 5800") has a word before its number, so it still counts.

    Floor/unit tokens after the number ("Mendoza 5235 2°13") are ignored.
    """
    if not raw:
        return None
    parts = _primary_parts(_prepare(raw))
    tokens = _tokens(" ".join(parts))
    if any(t in _INTERSECTION_TOKENS for t in tokens):
        return None
    idx = _house_number_index(tokens)
    if idx is None:
        return None
    if len(parts) > 1:
        last = _tokens(parts[-1])
        if last and last[0].isdigit():
            return None
    number = int(tokens[idx])
    return None if number % 100 == 0 else number
