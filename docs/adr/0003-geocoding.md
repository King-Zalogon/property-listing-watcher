# ADR 0003: cached, conservative CABA geocoding

Status: accepted; records decisions implemented in #224, #301 and #332.

Published barrio labels take precedence. Canonicalize aliases to the 48 official
CABA barrios; infer missing labels only from evidence with recorded provenance.
Georef requests run on the laptop, are cached per address and resumable. Accept
only unambiguous coordinates consistent with the published barrio's comuna.
Never geocode during a viewer request or fabricate a location for an ambiguous
address. Offline tests use recorded responses and labelled examples.

Publish lat/lon and provenance to the viewer. At this dataset size, the existing
bounding-box plus haversine SQL query provides radius search; PostGIS is deferred,
not a prerequisite to the map. Any future geography column must be additive and
preserve access policies. Source licensing and conservative accuracy take priority
over apparent coverage.
