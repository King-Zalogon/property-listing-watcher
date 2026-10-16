# Leaflet 1.9.4 (vendored, unmodified)

BSD-2-Clause (see LICENSE). Map library for the viewer's Map page (Issue #227).

- Source: https://unpkg.com/leaflet@1.9.4/dist/leaflet.js and `leaflet.css`, `LICENSE` from the same package.
- Integrity (SHA-256, equal to the hashes Leaflet publishes at https://leafletjs.com/download.html):
  - `leaflet.js`  `sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=`
  - `leaflet.css` `sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=`
- Only the two files are kept: the page draws circle markers, so none of Leaflet's marker images are needed.
- Tiles come from OpenStreetMap (`https://tile.openstreetmap.org`, © OpenStreetMap contributors, ODbL); the attribution
  is shown on the map. A tile request tells OSM which area is viewed and the viewer's origin, nothing about listings.
