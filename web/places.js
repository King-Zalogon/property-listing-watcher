// What is near a listing (Issue #236). Pure, no DOM. The numbers come from the laptop (straight-line meters to the
// nearest subte, train, metrobús and park of at least one hectare); null means nothing within 5 km or not located.

const MODES = ["subte", "tren", "metrobus", "park"];

// A short distance: "320 m", "1,2 km" (Spanish decimals), rounded to 10 m under 1 km and to 100 m above.
export function distanceText(meters, lang = "es") {
  if (meters === null || meters === undefined || meters === "") return "";
  const m = Number(meters);
  if (!Number.isFinite(m) || m < 0) return "";
  if (m < 1000) return `${Math.max(10, Math.round(m / 10) * 10)} m`;
  const km = (Math.round(m / 100) / 10).toFixed(1);
  return `${lang === "es" ? km.replace(".", ",") : km} km`;
}

// [{ mode, meters, name, ha }] for the modes the listing has, nearest first.
export function nearbyPlaces(listing) {
  if (!listing) return [];
  const out = [];
  for (const mode of MODES) {
    const meters = listing[mode === "park" ? "park_m" : `${mode}_m`];
    if (meters === null || meters === undefined) continue;
    out.push({
      mode,
      meters: Number(meters),
      name:
        (mode === "park"
          ? listing.park_name
          : mode === "subte"
            ? listing.subte_name
            : mode === "tren"
              ? listing.tren_name
              : "") || "",
      ha:
        mode === "park" &&
        listing.park_ha !== null &&
        listing.park_ha !== undefined
          ? Number(listing.park_ha)
          : null,
    });
  }
  return out.sort((a, b) => a.meters - b.meters);
}
