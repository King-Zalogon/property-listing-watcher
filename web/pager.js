// Paging helpers for the All listings page (Issue #182). Pure functions, no DOM.
export const PAGE_SIZES = [25, 50, 100];
export const DEFAULT_PAGE_SIZE = 50;

// How many pages `total` rows make at `size` per page (at least 1, so an empty list is "Page 1 of 1").
export function pageCount(total, size) {
  return Math.max(1, Math.ceil(Math.max(0, total) / size));
}

// The numbers to show under the table: the first and last page and a few around the current one, with
// "…" for a gap: pageWindow(6, 120) -> [1, "…", 4, 5, 6, 7, 8, "…", 120].
export function pageWindow(current, total, around = 2) {
  const out = [];
  let last = 0;
  for (let n = 1; n <= total; n += 1) {
    if (n === 1 || n === total || Math.abs(n - current) <= around) {
      if (n - last > 1) out.push("…");
      out.push(n);
      last = n;
    }
  }
  return out;
}
