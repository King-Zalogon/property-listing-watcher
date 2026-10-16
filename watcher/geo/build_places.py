"""Build ``data/places.json`` from the Buenos Aires City open-data files (Issue #236).

    python -m watcher.geo.build_places RAW_DIR

``RAW_DIR`` holds the four GeoJSON files named in ``SOURCES`` (see ``data/SOURCES.md`` for where they come from and
the licence). The raw files are not kept in the repo (the parks file is 18 MB); the compact result is. The build is
deterministic, so rebuilding from the same files gives the same bytes.
"""
import json
import sys
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
MIN_PARK_M2 = 10_000        # "a park of at least one hectare"
MAX_RING_POINTS = 40        # boundary samples kept per park

SOURCES = {
    "subte": "subte.geojson",
    "metrobus": "metrobus.geojson",
    "tren": "tren.geojson",
    "parques": "parques.geojson",
}


def _load(raw, key):
    return json.loads((Path(raw) / SOURCES[key]).read_text(encoding="utf-8"))["features"]


def _round(lat, lon):
    return [round(lat, 5), round(lon, 5)]       # ~1 m


def _stations(raw):
    subte = sorted(
        [f["properties"]["estacion"].strip(), f["properties"]["linea"], *_round(f["geometry"]["coordinates"][1],
                                                                             f["geometry"]["coordinates"][0])]
         for f in _load(raw, "subte"))
    tren = sorted(
        [f["properties"]["nombre"].strip(), (f["properties"].get("linea") or "").strip(),
          *_round(f["geometry"]["coordinates"][1], f["geometry"]["coordinates"][0])]
         for f in _load(raw, "tren"))
    metrobus = sorted(
        [(f["properties"].get("DIRECCION") or f["properties"].get("CALLE") or "").strip(),
          *_round(f["geometry"]["coordinates"][1], f["geometry"]["coordinates"][0])]
         for f in _load(raw, "metrobus"))
    return subte, tren, metrobus


def _outer_ring(geometry):
    """Longest outer ring of a (Multi)Polygon, as [lon, lat] pairs."""
    polys = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
    rings = [p[0] for p in polys if p]
    return max(rings, key=len)


def _sample(ring):
    step = max(1, len(ring) // MAX_RING_POINTS)
    points = ring[::step]
    return [_round(lat, lon) for lon, lat in points[:MAX_RING_POINTS]]


def _parks(raw):
    parks = []
    for f in _load(raw, "parques"):
        props = f["properties"]
        area = props.get("area") or 0
        if area < MIN_PARK_M2 or not f.get("geometry"):
            continue
        ring = _outer_ring(f["geometry"])
        parks.append({"name": (props.get("nombre") or props.get("nom_mapa") or "").strip(),
                      "ha": round(area / 10_000, 1), "ring": _sample(ring)})
    return sorted(parks, key=lambda p: (-p["ha"], p["name"]))


def build(raw):
    subte, tren, metrobus = _stations(raw)
    return {"subte": subte, "tren": tren, "metrobus": metrobus, "parks": _parks(raw)}


def main(argv):
    if len(argv) != 2:
        raise SystemExit(__doc__)
    DATA.mkdir(exist_ok=True)
    out = DATA / "places.json"
    out.write_text(json.dumps(build(argv[1]), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{out} ({out.stat().st_size} bytes)")


if __name__ == "__main__":
    main(sys.argv)
