"""Pinned normalized output over saved catalogs: changes require a reviewed fixture diff."""
import json
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from watcher.platforms.base import ParsedListing
from watcher.platforms.generic import GenericConfigAdapter
from watcher.platforms.pixel import PixelAdapter
from watcher.platforms.presets import preset_for
from watcher.platforms.site_specs import spec_for_host
from watcher.platforms.tokko import TokkoAdapter
from watcher.platforms.xintel import XintelAdapter

FIXTURES = Path(__file__).with_name("fixtures")
CASES = [
    ("venta_page1.html", "tokko", "https://www.hakimprop.com.ar"),
    ("tokko_theme_b.html", "tokko", "https://tokko-b.example"),
    ("tokko_theme_c_beit.html", "tokko", "https://tokko-c.example"),
    ("mandia_sale_p1.html", "pixel", "https://mandiapropiedades.com"),
    ("mandia_sale_p2.html", "pixel", "https://mandiapropiedades.com"),
    ("xintel_bonillo_page0.json", "xintel", "https://bonillopropiedades.com.ar"),
    ("elite_venta.html", "realhomes", "https://elitepropiedades.com.ar"),
    ("marcolini_resultados_venta.html", "generic", "https://marcoliniprop.com"),
    ("ashardjian_ventacasa.html", "generic", "https://ashardjian.com.ar"),
    ("lopezmagnolio_venta.html", "generic", "https://lopezmagnolio.com"),
    ("desimonegrillo_venta.html", "generic", "https://desimonegrillo.com.ar"),
    ("oppel_venta.html", "generic", "https://oppel.com.ar"),
]


def adapter_for(kind, base):
    site = SimpleNamespace(base_url=base, platform=kind, site_config={"user_id": "600", "inm": "BNP", "apiK": "test"})
    if kind == "tokko":
        return TokkoAdapter(site, client=None)
    if kind == "pixel":
        return PixelAdapter(site, client=None)
    if kind == "xintel":
        return XintelAdapter(site, client=None)
    spec = preset_for("realhomes") if kind == "realhomes" else spec_for_host(base.split("//")[1])
    return GenericConfigAdapter(site, client=None, spec=spec)


def normalized(rows):
    # The dataclass is a deliberate whitelist: never archive arbitrary source/CRM fields.
    return json.loads(json.dumps([asdict(row) for row in sorted(rows, key=lambda r: r.publication_id)],
                                 default=lambda value: str(value) if isinstance(value, Decimal) else value))


@pytest.mark.parametrize("name,kind,base", CASES, ids=[case[0] for case in CASES])
def test_real_catalog_normalized_contract(name, kind, base):
    expected = json.loads((FIXTURES / "adapter_contracts.json").read_text(encoding="utf-8"))[name]
    html = (FIXTURES / name).read_text(encoding="utf-8")
    adapter = adapter_for(kind, base)
    first = adapter.parse_cards(html)
    assert first, name  # an empty snapshot never constitutes a useful contract
    assert all(isinstance(row, ParsedListing) and row.has_core_fields() for row in first)
    assert len({row.publication_id for row in first}) == len(first)
    assert normalized(first) == expected, name
    assert normalized(adapter.parse_cards(html)) == expected, name


@pytest.mark.parametrize("kind,base", [
    ("tokko", "https://www.hakimprop.com.ar"), ("pixel", "https://mandiapropiedades.com"),
    ("xintel", "https://bonillopropiedades.com.ar"), ("generic", "https://oppel.com.ar"),
])
@settings(max_examples=40, deadline=None)
@given(st.text(max_size=300))
def test_adapter_boundary_handles_unrecognized_input_without_fabricating_listings(kind, base, text):
    # No card classes or valid API envelope: arbitrary text is not evidence of a property.
    rows = adapter_for(kind, base).parse_cards(text)
    assert rows == []
