# ADR 0004: retain photo URLs, never image copies

Status: accepted; owner decision 2026-10-06, #242/#231.

The viewer benefits from a source thumbnail. Store only the main public photo's
HTTP(S) URL and optional structured listing facts. Do not download images into
our storage or retain descriptions, contact details, photos, image hashes or face
features. Text may be parsed transiently for explicitly supported facts, but must
not be retained in observations or logs.

Render third-party URLs defensively, provide a missing-image fallback, reserve
image dimensions and lazy-load offscreen images. Privacy minimization remains an
adapter boundary contract. Tests and screenshots must not depend on remote image
availability. This exception permits a URL, not a new image-collection pipeline.
