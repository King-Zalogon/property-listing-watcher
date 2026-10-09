"""A synthetic market with a known hedonic price, to test the valuation method (Issue #233).

Prices follow log(price) = log(barrio USD/m² · m²^0.95) + facts + drift + noise, with noisier houses
than flats (heteroscedastic, as real listings are) and some facts missing, as they are on real
sites. The backtest on it is the committed test artifact; real-data numbers come from
``manage.py value_listings`` on the owner's database.
"""
import math
import random
from datetime import timedelta

from .features import EPOCH, Row

BARRIO_USD_M2 = {"Palermo": 3300, "Belgrano": 3100, "Núñez": 3000, "Recoleta": 3200, "Caballito": 2400,
                 "Villa Urquiza": 2500, "Coghlan": 2500, "Almagro": 2100, "Flores": 1900, "Villa Lugano": 1100}
TYPES = {"departamento": 0.0, "ph": -0.08, "casa": -0.05}


def rows(n=1200, seed=7, months=12, noise=0.12):
    rng = random.Random(seed)
    out = []
    for i in range(n):
        barrio = rng.choice(list(BARRIO_USD_M2))
        kind = rng.choices(list(TYPES), weights=(70, 20, 10))[0]
        m2 = rng.uniform(28, 75) if kind == "departamento" else rng.uniform(55, 180)
        rooms = max(1, round(m2 / 22 + rng.gauss(0, 0.5)))
        age = rng.choice([None, 0, 5, 15, 30, 50])
        garage = rng.random() < 0.3
        floor = rng.randint(0, 12) if kind == "departamento" else 0
        t = rng.uniform(0, months)
        log_price = (math.log(BARRIO_USD_M2[barrio]) + 0.95 * math.log(m2) + TYPES[kind]
                     + 0.06 * garage - 0.003 * (age or 0) + 0.008 * floor + 0.003 * t
                     + rng.gauss(0, noise * (1.6 if kind == "casa" else 1.0)))
        features = {
            "log_m2": math.log(m2), "rooms": float(rooms), "bathrooms": math.nan,
            "age_years": float(age) if age is not None else math.nan, "floor_level": float(floor),
            "log_expensas_m2": math.nan, "amenity_count": math.nan, "months": t,
            "lat": math.nan, "lon": math.nan,
            "a_estrenar": float(age == 0) if age is not None else math.nan,
            "garage": float(garage) if rng.random() < 0.8 else math.nan,
            "balcony": math.nan, "terrace": math.nan, "apto_credito": math.nan,
            "location": barrio, "zone": "caba", "property_type": kind, "surface_kind": "covered", "disposition": "",
        }
        out.append(Row(f"s{i}", EPOCH + timedelta(days=30.44 * t), math.exp(log_price), features, i,
                       site=rng.choice(("Hakim", "Mandia", "Elite"))))
    return out
