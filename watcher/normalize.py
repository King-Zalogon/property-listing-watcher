"""Field normalization helpers.

Argentine number formats differ *by field* (kickstart / M1 Change #3):
  * prices use a dot as the THOUSANDS separator  -> "USD218.000" == 218000
  * m2 uses a dot as the DECIMAL separator       -> "47.46 m2"  == 47.46
so each has its own parser. Do not run one numeric cleaner over both.
"""
import re
import unicodedata
from decimal import Decimal, InvalidOperation

from .models import Currency, Operation

_NUM_RE = re.compile(r"[\d.,]+")

# Map location-name variants to one canonical neighborhood. Extensible; the
# v1 target is Villa Urquiza, which Hakim lists as both forms (kickstart §5).
NEIGHBORHOOD_ALIASES = {
    "villa urquiza": "Villa Urquiza",
    "urquiza r": "Villa Urquiza",
}

_OPERATION_MAP = {
    "venta": Operation.SALE,
    "alquiler": Operation.RENT,
    "alquiler temporario": Operation.RENT,
}


def parse_price(text):
    """('USD218.000') -> (Decimal('218000'), 'USD'). Returns (None, cur) if no number.

    AR convention: '.' thousands, ',' decimal.
    """
    if not text:
        return None, ""
    low = text.lower()
    if "usd" in low or "u$s" in low:
        currency = Currency.USD
    elif "$" in text:
        currency = Currency.ARS
    else:
        currency = ""

    m = _NUM_RE.search(text)
    if not m:
        return None, currency
    num = m.group(0).replace(".", "").replace(",", ".")
    try:
        return Decimal(num), currency
    except InvalidOperation:
        return None, currency


def parse_m2(text):
    """('47.46 m2') -> Decimal('47.46'). Dot is the decimal separator here."""
    if not text:
        return None
    m = _NUM_RE.search(text)
    if not m:
        return None
    num = m.group(0).replace(",", ".")
    # Defensive: if several dots appear, treat only the last as decimal.
    if num.count(".") > 1:
        head, tail = num.rsplit(".", 1)
        num = head.replace(".", "") + "." + tail
    try:
        return Decimal(num)
    except InvalidOperation:
        return None


def compute_cost_per_m2(usd_price, m2):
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


def parse_rooms(text):
    """Pure integer -> int, else None (expensas '$ 60.000' / 'Este' yield None)."""
    if not text:
        return None
    m = re.fullmatch(r"\s*(\d+)\s*", text)
    return int(m.group(1)) if m else None


def normalize_neighborhood(raw):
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


def normalize_operation(raw):
    """'Venta' -> Operation.SALE; unknown -> '' ."""
    if not raw:
        return ""
    return _OPERATION_MAP.get(raw.strip().lower(), "")


def _fold_accents(text):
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


def _is_name_token(t):
    """A real street-name word: alphabetic, and not a connector or street-type."""
    return t.isalpha() and t not in _CONNECTOR_TOKENS and t not in _STREET_TYPE_TOKENS


def address_block_key(raw):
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

    Returns '' (a "cannot compare" sentinel, never matched by dedup) for an
    empty address, an intersection/corner reference, or anything that reduces to
    no real street name.
    """
    if not raw:
        return ""
    s = _fold_accents(raw).lower()
    # Drop a trailing cross-street / locality clause: everything from the first
    # comma, "e/" (entre) or " entre " onward is secondary context, not the
    # primary address ("9 de Julio 3900, E/ S. del Estero y Santa Fé").
    s = re.split(r",|\be/|\bentre\b", s, maxsplit=1)[0]
    s = re.sub(r"[.,;:º°#]", " ", s)
    tokens = s.split()
    if not tokens:
        return ""
    # Intersection: no single street number -> decline (empty key).
    if any(t in _INTERSECTION_TOKENS for t in tokens):
        return ""

    # House number = first digit-run appearing AFTER a real street-name word.
    number, house_idx = "", None
    seen_name = False
    for i, t in enumerate(tokens):
        if t.isdigit():
            if seen_name:
                number, house_idx = t, i
                break
        elif _is_name_token(t):
            seen_name = True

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
