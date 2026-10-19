# Places data (Issue #236)

`places.json` is derived from the Buenos Aires City open data portal (https://data.buenosaires.gob.ar), published under
**CC-BY-2.5-AR** (attribution required): "Gobierno de la Ciudad Autónoma de Buenos Aires, Buenos Aires Data".

| Part | Dataset (portal page) | File used | Notes |
|---|---|---|---|
| `subte` | `subte-estaciones` (SBASE) | `estaciones_de_subte.geojson` | one row per station and line |
| `metrobus` | `metrobus` | `estaciones-de-metrobus.geojson` | stops, named by their address |
| `tren` | `estaciones-ferrocarril` | `estaciones_ferroviarias.geojson` | includes stations outside the City |
| `parks` | `espacios-verdes` (Secretaría de Desarrollo Urbano) | `espacio_verde_publico.geojson` | public green spaces of at least 1 ha (163 of 2,176); the outline is sampled to 40 points |

Retrieved 2026-10-15 with plain read-only GETs (dataset pages respect the portal's robots.txt and its 10 s crawl delay;
the files come from `cdn.buenosaires.gob.ar`). The raw files are not kept in the repo (the parks file alone is 18 MB):
download them under the names above into one folder and run

    python -m watcher.geo.build_places RAW_DIR

The output is deterministic. The portal updates these datasets about yearly; rebuild then.
