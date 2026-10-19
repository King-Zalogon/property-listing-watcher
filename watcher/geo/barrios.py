"""The 48 official barrios of the City of Buenos Aires and the names agencies use for them (#224).

Agencies spell barrios their own way ("Nunez", "NUÑEZ", "Nuñez"), use sub-barrios or market
names ("Belgrano R", "Palermo Soho", "Barrio Norte") and append the province ("Villa Devoto,
Capital Federal"). ``canonical_barrio`` maps all of that to one official name, so a search for
Núñez finds every Núñez listing. Names it can't place (GBA localities, unknown text) are left as
published: they are not CABA barrios, and guessing would be worse than keeping them.

Official list and spelling: Gobierno de la Ciudad de Buenos Aires, "Barrios" (48).
"""
import re
import unicodedata
from functools import lru_cache

OFFICIAL_BARRIOS = (
    "Agronomía", "Almagro", "Balvanera", "Barracas", "Belgrano", "Boedo", "Caballito", "Chacarita",
    "Coghlan", "Colegiales", "Constitución", "Flores", "Floresta", "La Boca", "La Paternal", "Liniers",
    "Mataderos", "Monte Castro", "Monserrat", "Nueva Pompeya", "Núñez", "Palermo", "Parque Avellaneda",
    "Parque Chacabuco", "Parque Chas", "Parque Patricios", "Puerto Madero", "Recoleta", "Retiro",
    "Saavedra", "San Cristóbal", "San Nicolás", "San Telmo", "Vélez Sarsfield", "Versalles",
    "Villa Crespo", "Villa del Parque", "Villa Devoto", "Villa General Mitre", "Villa Lugano",
    "Villa Luro", "Villa Ortúzar", "Villa Pueyrredón", "Villa Real", "Villa Riachuelo",
    "Villa Santa Rita", "Villa Soldati", "Villa Urquiza",
)


def fold(text: str | None) -> str:
    """Lower case, no accents, no punctuation, single spaces: the key aliases are looked up by."""
    text = "".join(c for c in unicodedata.normalize("NFKD", text or "") if not unicodedata.combining(c))
    text = re.sub(r"[^a-z0-9 ]+", " ", text.lower())
    return " ".join(text.split())


# Sub-barrios, market names and common misspellings -> official barrio. Only unambiguous ones:
# names that span several barrios ("Congreso", "Catalinas") are deliberately left out.
_ALIASES = {
    "montserrat": "Monserrat",
    "velez sarfield": "Vélez Sarsfield", "velez": "Vélez Sarsfield",
    "paternal": "La Paternal", "boca": "La Boca", "pompeya": "Nueva Pompeya",
    "villa gral mitre": "Villa General Mitre", "villa gral. mitre": "Villa General Mitre",
    "devoto": "Villa Devoto", "lugano": "Villa Lugano", "urquiza": "Villa Urquiza",
    "villa urquiza r": "Villa Urquiza", "urquiza r": "Villa Urquiza",
    "belgrano r": "Belgrano", "belgrano c": "Belgrano", "belgrano chico": "Belgrano",
    "barrancas de belgrano": "Belgrano", "bajo belgrano": "Belgrano",
    "palermo soho": "Palermo", "palermo hollywood": "Palermo", "palermo chico": "Palermo",
    "palermo viejo": "Palermo", "palermo nuevo": "Palermo", "palermo botanico": "Palermo",
    "palermo queens": "Palermo", "alto palermo": "Palermo", "las canitas": "Palermo",
    "botanico": "Palermo",
    "barrio norte": "Recoleta",
    "abasto": "Balvanera", "once": "Balvanera",
    "microcentro": "San Nicolás", "tribunales": "San Nicolás",
    "parque centenario": "Caballito", "primera junta": "Caballito",
    "caballito norte": "Caballito", "caballito sur": "Caballito",
    "flores norte": "Flores", "flores sur": "Flores",
}

_LOOKUP = {fold(name): name for name in OFFICIAL_BARRIOS}
_LOOKUP.update({fold(alias): name for alias, name in _ALIASES.items()})

# Province / city qualifiers agencies append: never a barrio on their own.
QUALIFIERS = {"capital federal", "caba", "c a b a", "ciudad autonoma de buenos aires",
               "buenos aires", "argentina", "gba norte", "gba"}


@lru_cache(maxsize=4096)
def canonical_barrio(raw: str | None) -> str | None:
    """The official barrio ``raw`` names, or None when it names none (GBA, unknown, empty).

    Tries the whole text, then each comma part ("Villa Devoto, Capital Federal"; Tokko's
    "Urquiza R, Villa Urquiza")."""
    if not raw:
        return None
    whole = fold(raw)
    if whole in _LOOKUP:
        return _LOOKUP[whole]
    parts = [part for part in (fold(p) for p in raw.split(",")) if part and part not in QUALIFIERS]
    for part in parts:
        if part in _LOOKUP:
            return _LOOKUP[part]
    # "Belgrano Barrancas", "Almagro Norte": a barrio name followed by a sub-area. Only a leading
    # match: "Las Flores" (a GBA town) must not read as Flores. Owner data, 2026-10-10.
    for part in parts:
        words = part.split()
        for n in range(len(words) - 1, 0, -1):
            prefix = " ".join(words[:n])
            if prefix in _LOOKUP:
                return _LOOKUP[prefix]
    return None


def same_barrio(a: str | None, b: str | None) -> bool:
    """Two neighbourhood names that mean the same place (canonical when both are CABA barrios)."""
    ca, cb = canonical_barrio(a), canonical_barrio(b)
    if ca and cb:
        return ca == cb
    return fold(a) == fold(b) and bool(fold(a))


# The comuna each barrio belongs to (Ley 1777; every barrio lies inside one comuna). A geocoder
# that puts a listing published in Núñez into Comuna 14 has matched the wrong street.
COMUNA = {
    **dict.fromkeys(("Retiro", "San Nicolás", "Puerto Madero", "San Telmo", "Monserrat", "Constitución"), 1),
    "Recoleta": 2,
    **dict.fromkeys(("Balvanera", "San Cristóbal"), 3),
    **dict.fromkeys(("La Boca", "Barracas", "Parque Patricios", "Nueva Pompeya"), 4),
    **dict.fromkeys(("Almagro", "Boedo"), 5),
    "Caballito": 6,
    **dict.fromkeys(("Flores", "Parque Chacabuco"), 7),
    **dict.fromkeys(("Villa Soldati", "Villa Riachuelo", "Villa Lugano"), 8),
    **dict.fromkeys(("Liniers", "Mataderos", "Parque Avellaneda"), 9),
    **dict.fromkeys(("Villa Real", "Monte Castro", "Versalles", "Floresta", "Vélez Sarsfield", "Villa Luro"), 10),
    **dict.fromkeys(("Villa General Mitre", "Villa Devoto", "Villa del Parque", "Villa Santa Rita"), 11),
    **dict.fromkeys(("Coghlan", "Saavedra", "Villa Urquiza", "Villa Pueyrredón"), 12),
    **dict.fromkeys(("Núñez", "Belgrano", "Colegiales"), 13),
    "Palermo": 14,
    **dict.fromkeys(("Chacarita", "Villa Crespo", "La Paternal", "Villa Ortúzar", "Agronomía", "Parque Chas"), 15),
}
