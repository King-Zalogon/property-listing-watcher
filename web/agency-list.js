// Browser-side parsing for the public agency candidate list. Keep this in
// step with watcher.services.agency_list.normalize_url.
export const PUBLIC_AGENCY_LIST_URL =
  "https://raw.githubusercontent.com/King-Zalogon/crumpled_paper_thrower/main/agencies.txt";

export function normalizeAgencyUrl(value) {
  let candidate = typeof value === "string" ? value.trim() : "";
  if (!candidate || /\s/.test(candidate)) return "";

  const hasScheme = /^[a-z][a-z\d+.-]*:/i.test(candidate);
  if (hasScheme && !/^https?:\/\//i.test(candidate)) return "";
  if (!/^https?:\/\//i.test(candidate)) candidate = `https://${candidate}`;

  try {
    const parsed = new URL(candidate);
    if (
      !/^https?:$/.test(parsed.protocol) ||
      !parsed.hostname ||
      parsed.username ||
      parsed.password
    )
      return "";
    const hostname = parsed.hostname.toLowerCase().replace(/^www\./, "");
    const port = parsed.port ? `:${parsed.port}` : "";
    const path = parsed.pathname.replace(/\/+$/, "");
    const normalized = `https://${hostname}${port}${path}`;
    return normalized.length <= 500 ? normalized : "";
  } catch {
    return "";
  }
}

export function parseAgencyList(text) {
  const urls = new Set();
  let invalid = 0;
  let duplicates = 0;

  for (const line of String(text || "")
    .replace(/^\uFEFF/, "")
    .split(/\r?\n/)) {
    const value = line.trim();
    if (!value || value.startsWith("#")) continue;
    const url = normalizeAgencyUrl(value);
    if (!url) invalid += 1;
    else if (urls.has(url)) duplicates += 1;
    else urls.add(url);
  }

  return { urls: [...urls].sort(), invalid, duplicates };
}

export function missingAgencyUrls(urls, siteUrls, requestUrls) {
  const known = new Set(
    [...siteUrls, ...requestUrls].map(normalizeAgencyUrl).filter(Boolean),
  );
  return urls.filter((url) => !known.has(normalizeAgencyUrl(url)));
}
