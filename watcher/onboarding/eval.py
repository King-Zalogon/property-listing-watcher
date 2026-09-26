"""Ground-truth evaluation of synth.py on saved fixture pages."""
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from ..models import Platform
from ..platforms.generic import GenericConfigAdapter
from ..platforms.pixel import PixelAdapter
from ..platforms.presets import preset_for
from ..platforms.tokko import TokkoAdapter
from .synth import synthesize

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"

# (fixture, base_url, ground-truth parser)
CASES = [
    ("venta_page1.html", "https://www.hakimprop.com.ar",
     lambda site: TokkoAdapter(site, client=None)),
    ("tokko_theme_b.html", "https://tokko-b.example", lambda site: TokkoAdapter(site, client=None)),
    ("tokko_theme_c_beit.html", "https://tokko-c.example", lambda site: TokkoAdapter(site, client=None)),
    ("mandia_sale_p1.html", "https://mandiapropiedades.com",
     lambda site: PixelAdapter(SimpleNamespace(base_url=site.base_url, site_config={"user_id": "600"}),
                               client=None)),
    ("elite_venta.html", "https://elitepropiedades.com.ar",
     lambda site: GenericConfigAdapter(site, client=None, spec=preset_for(Platform.REALHOMES))),
]


@dataclass
class EvalRow:
    page: str
    truth: int
    found: int
    recall: float
    price_agree: float
    m2: float
    card_selector: str
    spec: dict


def evaluate():
    rows = []
    for name, base, truth_parser in CASES:
        html = (FIXTURES / name).read_text(encoding="utf-8")
        site = SimpleNamespace(base_url=base, platform="other")
        truth = truth_parser(site).parse_cards(html)
        spec, score = synthesize(html, base_url=base)
        found = score.listings
        truth_prices = sorted(p.native_price for p in truth if p.native_price is not None)
        found_prices = sorted(p.native_price for p in found if p.native_price is not None)
        common = len(set(truth_prices) & set(found_prices))
        rows.append(EvalRow(
            page=name, truth=len(truth), found=len(found),
            recall=min(len(found), len(truth)) / len(truth) if truth else 0.0,
            price_agree=common / len(set(truth_prices)) if truth_prices else 0.0,
            m2=score.m2, card_selector=spec["card_selector"] if spec else "", spec=spec))
    return rows
