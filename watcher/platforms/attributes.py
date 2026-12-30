"""Deterministic extraction of optional Argentine property attributes.

Only normalized facts leave this module. Source description text is input-only
and must never be attached to a ParsedListing, model or log.
"""
from __future__ import annotations

import html
import re
import unicodedata
from decimal import Decimal
from urllib.parse import urljoin, urlsplit

from ..normalize import parse_m2, parse_price

AMENITIES = frozenset({
    "air_conditioning", "elevator", "gym", "grill", "heating", "jacuzzi",
    "laundry", "playroom", "pool", "quincho", "sauna", "security_24h",
    "solarium", "sports_court", "sum",
})
ATTRIBUTE_COVERAGE_FIELDS = (
    "expensas_ars", "age_years", "a_estrenar", "garage", "balcony", "terrace",
    "floor", "disposition", "orientation", "apto_credito", "amenities",
    "covered_m2", "total_m2", "rooms", "bathrooms", "main_photo_url",
)

_ORIENTATIONS = {
    "norte": "N", "sur": "S", "este": "E", "oriente": "E", "oeste": "W",
    "noreste": "NE", "noroeste": "NW", "sudeste": "SE", "sureste": "SE",
    "sudoeste": "SW", "suroeste": "SW",
}
# In free text a compass word needs its context: "este departamento" and "zona norte" orient nothing (Issue #449).
_ORIENTATION_RE = re.compile(
    r"\b(?:orientacion|orientad[oa]s?)\s*:?\s*(?:hacia\s+el\s+|hacia\s+|al\s+)?("
    + "|".join(sorted(_ORIENTATIONS, key=len, reverse=True)) + r")\b")
_DISPOSITIONS = {
    "frente": "front", "al frente": "front", "contrafrente": "rear",
    "contra frente": "rear", "interno": "interior", "interna": "interior",
    "lateral": "side",
}
_AMENITY_TERMS = {
    "air_conditioning": ("aire acondicionado", "aire acondicionado individual"),
    "elevator": ("ascensor", "ascensores"),
    "gym": ("gimnasio", "gym"),
    "grill": ("parrilla", "parrillas"),
    "heating": ("calefaccion", "losa radiante", "radiadores"),
    "jacuzzi": ("jacuzzi", "hidromasaje"),
    "laundry": ("lavadero", "laundry"),
    "playroom": ("playroom", "sala de juegos"),
    "pool": ("piscina", "pileta"),
    "quincho": ("quincho",),
    "sauna": ("sauna",),
    "security_24h": ("seguridad 24 hs", "seguridad 24h", "vigilancia 24 hs", "seguridad las 24 horas"),
    "solarium": ("solarium",),
    "sports_court": ("cancha de tenis", "cancha de paddle", "cancha deportiva"),
    "sum": ("sum", "salon de usos multiples"),
}
_FIELD_KEYS = {
    "expensas_ars": ("expensas_ars", "expenses", "expense_amount", "expensas", "gastos_comunes"),
    "age_years": ("age_years", "antiquity", "antiguedad", "property_age"),
    "a_estrenar": ("a_estrenar", "brand_new", "is_new"),
    "garage": ("garage", "cochera", "cocheras", "parking"),
    "balcony": ("balcony", "balcon"),
    "terrace": ("terrace", "terraza"),
    "floor": ("floor", "floor_number", "piso", "planta"),
    "disposition": ("disposition", "disposicion"),
    "orientation": ("orientation", "orientacion"),
    "apto_credito": ("apto_credito", "mortgage_eligible", "credit_eligible"),
    "amenities": ("amenities", "amenities_list", "amenities_text"),
    "total_m2": ("total_m2", "total_surface", "surface_total", "superficie_total"),
    "covered_m2": ("covered_m2", "roofed_surface", "surface_covered", "superficie_cubierta"),
    "rooms": ("rooms", "room_amount", "ambientes", "dormitorios"),
    "bathrooms": ("bathrooms", "bathroom_amount", "banos", "baños"),
}


def _fold(value: object) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    return "".join(ch for ch in text if not unicodedata.combining(ch)).lower().strip()


def _key(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", "_", _fold(value)).strip("_")


def _lookup(data: dict, field: str):
    aliases = {_key(alias) for alias in _FIELD_KEYS[field]}
    for key, value in data.items():
        if _key(key) in aliases and value not in (None, ""):
            return value
    return None


def _boolean(value) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    text = _fold(value)
    if text in {"si", "s", "yes", "true", "1", "tiene", "con", "incluye"}:
        return True
    if text in {"no", "false", "0", "n", "sin", "no tiene", "no incluye"}:
        return False
    return None


def _amount(value, *, default_currency: str = "") -> tuple[Decimal | None, str]:
    amount, currency = parse_price(str(value or ""))
    if amount is None:
        return None, ""
    currency = currency or default_currency
    return amount, currency


_AMB_RE = re.compile(r"\b(\d{1,2})\s*amb(?:ientes?)?\b")
_BEDROOM_RE = re.compile(r"\b(\d{1,2})\s*(?:dormitorios?|habitacion(?:es)?)\b")
# "2 o 3 ambientes", "2 a 3 amb", "2 - 3 ambientes": a range is no single count.
_ROOMS_RANGE_RE = re.compile(r"\b\d{1,2}\s*(?:-|/|a|o|al|y)\s*\d{1,2}\s*(?:amb|dormitorio|habitacion)")


def parse_rooms_from_text(value: str) -> int | None:
    """Parse explicit room labels such as ``2 amb``, ``monoambiente`` or ``3 dormitorios``.

    Ambientes win over dormitorios when both appear; a range gives None."""
    text = _fold(value)
    if _ROOMS_RANGE_RE.search(text):
        return None
    if match := _AMB_RE.search(text):
        return int(match.group(1))
    if re.search(r"\bmono\s*ambientes?\b", text):
        return 1
    match = _BEDROOM_RE.search(text)
    return int(match.group(1)) if match else None


_ORDINALS = {
    "primer": 1, "primero": 1, "primera": 1, "segundo": 2, "segunda": 2,
    "tercer": 3, "tercero": 3, "tercera": 3, "cuarto": 4, "cuarta": 4,
    "quinto": 5, "quinta": 5, "sexto": 6, "sexta": 6, "septimo": 7,
    "septima": 7, "octavo": 8, "octava": 8, "noveno": 9, "novena": 9,
    "decimo": 10, "decima": 10,
}
_ORDINAL_WORDS = (
    "primer|primero|primera|segundo|segunda|tercer|tercero|tercera|cuarto|cuarta|"
    "quinto|quinta|sexto|sexta|septimo|septima|octavo|octava|noveno|novena"
)


def parse_floor(value: str) -> str:
    """Normalize ``3er piso``, ``décimo tercer piso``, PB or a basement label."""
    text = _fold(value)
    if re.search(r"\b(?:pb|planta baja)\b", text):
        return "PB"
    # NFKD folds the ordinal sign ``º`` to ``o``; accept that normalized form
    # alongside the literal symbols and common ordinal suffixes.
    basement = re.search(r"\b(\d*)\s*(?:er|do|to|ro|o|°)?\s*subsuelo\b", text)
    if basement:
        return f"SS{basement.group(1) or '1'}"
    numeric = re.search(r"\b(\d{1,2})\s*(?:er|do|to|ro|o|°)?\s*(?:piso|planta)\b", text)
    if numeric:
        return str(int(numeric.group(1)))
    words = rf"(?P<first>decimo|{_ORDINAL_WORDS})"
    spelled = re.search(
        rf"\b{words}(?:\s+(?P<second>{_ORDINAL_WORDS}))?\s+piso\b",
        text,
    )
    if not spelled:
        return ""
    first = _ORDINALS[spelled.group("first")]
    second = spelled.group("second")
    return str(first + _ORDINALS[second]) if first == 10 and second else str(first)


def _text_bool(text: str, terms: tuple[str, ...]) -> bool | None:
    normalized = _fold(text)
    for term in terms:
        t = re.escape(_fold(term))
        if re.search(rf"\b{t}\s*:\s*(?:no|false|0)\b", normalized):
            return False
        if re.search(rf"\b(?:sin|no tiene|no cuenta con|no posee|no incluye)\s+(?:un(?:a)?\s+)?{t}\b", normalized):
            return False
    for term in terms:
        t = re.escape(_fold(term))
        if re.search(rf"\b{t}\s*:\s*(?:si|yes|true|1)\b", normalized):
            return True
        if re.search(rf"\b(?:con|tiene|cuenta con|posee|incluye)\s+(?:un(?:a)?\s+)?{t}\b", normalized):
            return True
        if re.search(rf"\b{t}\b", normalized):
            # A plain attribute mention is positive only when it is not directly
            # negated; explicit fields above take precedence.
            occurrences = list(re.finditer(rf"\b{t}\b", normalized))
            if any(not _negated_before(normalized, match.start()) for match in occurrences):
                return True
    return None


def _negated_before(text: str, index: int) -> bool:
    prefix = text[max(0, index - 18):index]
    return bool(re.search(r"\b(?:sin|no|sin tener)\s+(?:un(?:a)?\s+)?$", prefix))


def _clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value or ""))).strip()


def _count(label: str, text: str) -> int | None:
    """The count next to a label: "Baños. 1", then "2 baños", then "Baños 1" (not "baño 60 m²", where the number
    belongs to what follows). None when there is none."""
    for pattern in (rf"\b(?:{label})\s*[.:]\s*(\d{{1,2}})\b", rf"(?<![\d.,])(\d{{1,2}})\s+(?:{label})\b",
                    rf"\b(?:{label})\s+(\d{{1,2}})\b(?!\s*(?:[.,]\d|m|dorm|hab|amb|ban|toil|coch|gar))"):
        if m := re.search(pattern, text):
            return int(m.group(1))
    return None


def _from_text(text: str) -> dict:
    normalized = _fold(_clean_text(text))
    result = {}

    if re.search(r"\bsin expensas\b", normalized):
        result["expensas_ars"] = Decimal("0")
    else:
        m = re.search(
            r"\bexpensas(?:\s+mensuales?)?\s*(?::|\bde\b)?\s*\$?\s*"
            r"(\d[\d.,]*\s*[kK]?)",
            _clean_text(text),
            re.I,
        )
        if not m:
            m = re.search(
                r"\$\s*(\d[\d.,]*\s*[kK]?)\s+expensas\b",
                _clean_text(text),
                re.I,
            )
        if m:
            amount, currency = _amount(m.group(1), default_currency="ARS")
            if amount is not None and currency == "ARS":
                result["expensas_ars"] = amount

    if re.search(r"\ba\s+estrenar\b", normalized):
        result.update(a_estrenar=True, age_years=0)
    else:
        age = re.search(
            r"\b(?:antiguedad|edad)\s*(?::|de)?\s*(\d{1,3})\s*anos?\b"
            r"|\b(\d{1,3})\s*anos?\s+de\s+antiguedad\b",
            normalized,
        )
        if age:
            result["age_years"] = int(age.group(1) or age.group(2))
            result["a_estrenar"] = False

    if floor := parse_floor(normalized):
        result["floor"] = floor
    for raw in sorted(_DISPOSITIONS, key=len, reverse=True):          # "contra frente" before "frente"
        if re.search(rf"\b{re.escape(raw)}\b", normalized):
            result["disposition"] = _DISPOSITIONS[raw]
            break
    if m := _ORIENTATION_RE.search(normalized):
        result["orientation"] = _ORIENTATIONS[m.group(1)]

    for field, terms in {
        "garage": ("cochera", "garage"),
        "balcony": ("balcon",),
        "terrace": ("terraza",),
        "apto_credito": ("apto credito", "apta credito", "apto a credito", "apta a credito"),
    }.items():
        value = _text_bool(normalized, terms)
        if value is not None:
            result[field] = value
    if (spaces := _count("cocheras?|garages?|garajes?", normalized)) is not None:
        result["garage"] = spaces > 0
    if re.search(r"\bno\s+(?:es\s+)?apto\s+a?\s+credito\b", normalized):
        result["apto_credito"] = False

    amenity_label = re.search(r"\bamenities?\s*:\s*(no|ninguno|ninguna)\b", normalized)
    amenities = set()
    for canonical, aliases in _AMENITY_TERMS.items():
        value = _text_bool(normalized, aliases)
        if value:
            amenities.add(canonical)
    if amenity_label:
        result["amenities"] = []
    elif amenities:
        result["amenities"] = sorted(amenities)

    if (bathrooms := _count("banos?", normalized)) is not None:
        result["bathrooms"] = bathrooms
    if total_rooms := parse_rooms_from_text(normalized):
        result["rooms"] = total_rooms
    if m := re.search(
        r"\b(?:sup(?:erficie|\.)?\s+)?total\s*:?\s*([\d.,]+)\s*(?:m\S*)?\s*/\s*"
        r"(?:sup(?:erficie|\.)?\s+)?cubierta\s*:?\s*([\d.,]+)",
        normalized,
    ):
        total, covered = parse_m2(m.group(1)), parse_m2(m.group(2))
        if total is not None and total > 0 and covered is not None and covered > 0:
            result["total_m2"], result["covered_m2"] = total, covered
    elif m := re.search(
        r"\b(?:(?:superficie|sup\.?)\s+total(?:\s+construida)?|area\s+total\s+construida)"
        r"\s*:?\s*"
        r"([\d.,]+)\s*m",
        normalized,
    ):
        parsed = parse_m2(m.group(1))
        if parsed is not None and parsed > 0:
            result["total_m2"] = parsed
    if m := re.search(r"\b(?:superficie|sup\.?)\s+cubierta\s*:?\s*([\d.,]+)\s*m", normalized):
        parsed = parse_m2(m.group(1))
        if parsed is not None and parsed > 0:
            result["covered_m2"] = parsed
    return result


def _structured_value(field: str, value):
    if field == "expensas_ars":
        amount, currency = _amount(value, default_currency="ARS")
        return amount if currency == "ARS" else None
    if field in {"age_years", "bathrooms", "rooms"}:
        if field == "rooms":
            rooms = parse_rooms_from_text(str(value))
            if rooms is None:
                rooms = _integer(value)
            return rooms if rooms and rooms > 0 else None
        return _integer(value)
    if field in {"total_m2", "covered_m2"}:
        parsed = parse_m2(str(value))
        return parsed if parsed is not None and parsed > 0 else None
    if field == "garage" and re.fullmatch(r"\d{1,2}", str(value).strip()):
        return int(value) > 0                 # a number of spaces
    if field in {"a_estrenar", "garage", "balcony", "terrace", "apto_credito"}:
        return _boolean(value)
    if field == "floor":
        return parse_floor(str(value)) or str(value).strip().upper()
    if field == "disposition":
        text = _fold(value)
        return _DISPOSITIONS.get(text, "")
    if field == "orientation":
        text = _fold(value)
        return _ORIENTATIONS.get(text, "")
    if field == "amenities":
        values = value if isinstance(value, (list, tuple, set)) else [value]
        found = set()
        for item in values:
            text = _fold(item)
            for canonical, aliases in _AMENITY_TERMS.items():
                if _fold(canonical) == text or any(_fold(alias) in text for alias in aliases):
                    found.add(canonical)
        if found:
            return sorted(found)
        if not values or _fold(value) in {"no", "ninguno", "ninguna", "none"}:
            return []
        return None
    return None


def _integer(value) -> int | None:
    if str(value or "").strip().startswith("-"):
        return None                           # Tokko's -1: under construction, not one year old
    m = re.search(r"\d{1,3}", str(value or ""))
    return int(m.group()) if m else None


def _photo_url(value, base_url: str) -> str:
    if isinstance(value, dict):
        value = value.get("image") or value.get("original") or value.get("thumb")
    if not isinstance(value, str) or not value.strip():
        return ""
    url = urljoin(base_url or "", value.strip())
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
        return ""
    return url[:1000]


def photo_candidate(image) -> str:
    """Read an image URL from a card while excluding theme/icon assets."""
    for name in ("data-src", "data-lazy-src", "data-original", "src"):
        value = image.attributes.get(name, "").strip()
        folded = value.lower()
        if (value and not folded.endswith(".svg") and "prop-icons/" not in folded
                and "video-360" not in folded and not folded.startswith("data:")):
            return value
    return ""


def extract_attributes(*, structured=None, text="", base_url="", photo_url="", initial=None, initial_sources=None):
    """Return normalized optional attributes and provenance, structured first."""
    structured = dict(structured or {})
    nested = structured.get("attributes")
    if isinstance(nested, dict):
        structured = {**structured, **nested}
    values = dict(initial or {})
    sources = dict(initial_sources or {})

    for field in _FIELD_KEYS:
        raw = _lookup(structured, field)
        if raw is None:
            continue
        parsed = _structured_value(field, raw)
        if parsed is not None and parsed != "":
            values[field] = parsed
            sources[field] = "structured"

    for field, parsed in _from_text(text).items():
        if field not in values or values[field] is None or values[field] == "":
            values[field] = parsed
            sources[field] = "description"

    photo = _photo_url(structured.get("main_photo_url") or structured.get("image") or photo_url, base_url)
    if photo:
        values["main_photo_url"] = photo
        sources["main_photo_url"] = "image"
    return values, sources


def attribute_coverage(listings) -> dict:
    """Coverage counts for core listings only; no source text or values escape."""
    valid = [listing for listing in listings if listing.has_core_fields()]
    total = len(valid)
    result = {}
    for name in ATTRIBUTE_COVERAGE_FIELDS:
        present = sum(
            getattr(listing, name, None) is not None
            and getattr(listing, name, None) != ""
            for listing in valid
        )
        result[name] = {
            "present": present,
            "total": total,
            "percent": round(100 * present / total, 1) if total else None,
        }
    return result
