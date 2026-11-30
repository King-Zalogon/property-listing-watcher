// Pure: turns a paused site's stored English note into a short reason the viewer can phrase in
// plain language. No DOM, no i18n; the view maps `kind` to a message. Stored data is unchanged.

// Returns { kind, ...vars }. kinds: robots | invalid | http | empty | generic.
export function parsePausedReason(note) {
  const text = String(note || "");
  if (text.includes("RobotsDisallowed")) return { kind: "robots" };
  const bad = text.match(
    /(\d+)\/(\d+) listings violate the normalized item contract/,
  );
  if (bad) {
    const fields = [];
    for (const m of text.matchAll(/\((?:missing|invalid)\s+([^)]+)\)/g)) {
      for (const f of m[1].split(/[,\s]+/)) {
        if (f && !fields.includes(f)) fields.push(f);
      }
    }
    return {
      kind: "invalid",
      bad: Number(bad[1]),
      total: Number(bad[2]),
      fields,
    };
  }
  const http = text.match(/HTTP error rate (\d+)%/);
  if (http) return { kind: "http", pct: Number(http[1]) };
  if (
    /catalog is empty|returned no listing cards/.test(text) ||
    /quality metrics: 0\/0 valid/.test(text)
  ) {
    return { kind: "empty" };
  }
  return { kind: "generic" };
}

// Robots blocks cannot be fixed by a replacement config; everything else can.
export function canAutoRepair(reason) {
  return reason.kind !== "robots";
}
