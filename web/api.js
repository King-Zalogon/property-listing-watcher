// Supabase access without a client library: Auth (GoTrue) for the session,
// PostgREST for data. Only the public anon key is used; row-level security
// decides what the signed-in viewer may read or write.
import { pointsByListing } from "./price-trend.js";

const CONFIG = window.PW_CONFIG || {};
const SESSION_KEY = "pw-session";

export class ApiError extends Error {
  constructor(message, status, code = null) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export function isConfigured() {
  return Boolean(CONFIG.supabaseUrl && CONFIG.anonKey);
}

function loadSession() {
  try {
    return JSON.parse(localStorage.getItem(SESSION_KEY) || "null");
  } catch {
    return null;
  }
}

function saveSession(session) {
  try {
    if (session) localStorage.setItem(SESSION_KEY, JSON.stringify(session));
    else localStorage.removeItem(SESSION_KEY);
  } catch {
    /* storage blocked: session lasts for this page only */
  }
  memorySession = session;
  window.dispatchEvent(new Event("pw-session-change"));
}

let memorySession = loadSession();

export function currentEmail() {
  return memorySession && memorySession.email;
}

// The signed-in person's id (the access token's `sub`), to recognise their own rows. null when unknown.
export function currentUserId() {
  try {
    const part = memorySession.access_token
      .split(".")[1]
      .replace(/-/g, "+")
      .replace(/_/g, "/");
    return JSON.parse(atob(part)).sub || null;
  } catch {
    return null;
  }
}

async function authRequest(path, body) {
  const resp = await fetch(`${CONFIG.supabaseUrl}/auth/v1${path}`, {
    method: "POST",
    headers: { apikey: CONFIG.anonKey, "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new ApiError(
      data.error_description || data.msg || data.message || "Sign-in failed",
      resp.status,
    );
  }
  return data;
}

function sessionFrom(data) {
  return {
    access_token: data.access_token,
    refresh_token: data.refresh_token,
    expires_at: Date.now() + (data.expires_in || 3600) * 1000,
    email: (data.user && data.user.email) || "",
  };
}

export async function signIn(email, password) {
  const data = await authRequest("/token?grant_type=password", {
    email,
    password,
  });
  saveSession(sessionFrom(data));
}

export async function signOut() {
  const s = memorySession;
  saveSession(null);
  if (s) {
    fetch(`${CONFIG.supabaseUrl}/auth/v1/logout`, {
      method: "POST",
      headers: {
        apikey: CONFIG.anonKey,
        Authorization: `Bearer ${s.access_token}`,
      },
    }).catch(() => {});
  }
}

async function accessToken() {
  const s = memorySession;
  if (!s) return null;
  if (Date.now() < s.expires_at - 60_000) return s.access_token;
  try {
    const data = await authRequest("/token?grant_type=refresh_token", {
      refresh_token: s.refresh_token,
    });
    const fresh = sessionFrom(data);
    fresh.email = fresh.email || s.email;
    saveSession(fresh);
    return fresh.access_token;
  } catch {
    saveSession(null);
    return null;
  }
}

export function isSignedIn() {
  return Boolean(memorySession);
}

// PostgREST request. `path` like "/listings?select=*"; throws ApiError(401)
// when the session is gone so the app can show the sign-in form.
/** @param {string} path @param {{method?: string, body?: unknown, prefer?: string, timeoutMs?: number}} [options] */
export async function rest(
  path,
  { method = "GET", body, prefer, timeoutMs = 0 } = {},
) {
  const token = await accessToken();
  if (!token) throw new ApiError("Signed out", 401);
  const headers = { apikey: CONFIG.anonKey, Authorization: `Bearer ${token}` };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (prefer) headers.Prefer = prefer;
  const resp = await fetch(`${CONFIG.supabaseUrl}/rest/v1${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    signal: timeoutMs ? AbortSignal.timeout(timeoutMs) : undefined,
  });
  if (resp.status === 401) {
    if (memorySession?.access_token === token) saveSession(null);
    throw new ApiError("Session expired", 401);
  }
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({}));
    throw new ApiError(
      err.message || `Request failed (${resp.status})`,
      resp.status,
      err.code,
    );
  }
  if (resp.status === 204 || method === "DELETE") return null;
  const text = await resp.text();
  return text ? JSON.parse(text) : null;
}

// ---- queries used by the views -------------------------------------------

const LISTING_COLS =
  "*,site:sites(name,base_url),triage(seen,dismissed_at,note,updated_at)";
const SITE_REQUEST_PAGE_SIZE = 1000;
const NO_HOOD_FILTER = "__none__";

// Triage is per person (Issue #156): each listing carries at most one row for the signed-in user, but
// PostgREST embeds a to-many relation as an array. Keep the object shape the views use.
const ownTriage = (rows) => {
  for (const row of rows)
    if (Array.isArray(row.triage)) row.triage = row.triage[0] || null;
  return rows;
};

// Read every row of a PostgREST collection, a page at a time (a response is capped).
async function restAll(path, pageSize = 1000) {
  const out = [];
  for (let offset = 0; ; offset += pageSize) {
    const rows = await rest(`${path}&offset=${offset}&limit=${pageSize}`);
    if (!Array.isArray(rows))
      throw new ApiError("Could not read the data", 500);
    out.push(...rows);
    if (rows.length < pageSize) return out;
  }
}

export const api = {
  feedbackQuota: () =>
    rest("/rpc/feedback_quota", { method: "POST", body: {}, timeoutMs: 30000 }),
  submitFeedback: (message, key) =>
    rest("/rpc/submit_feedback", {
      method: "POST",
      body: { p_message: message, p_submission_key: key },
      timeoutMs: 30000,
    }),
  feedbackPage: (offset = 0) =>
    rest(
      "/feedback?select=*,feedback_issues(*)&order=created_at.desc,id.desc&limit=21&offset=" +
        offset,
      { timeoutMs: 30000 },
    ),
  // The signed-in person's matches (Issue #160): user_matches joined to the shared listings. The listing
  // facts (price, new, price change, area comparison) are the same for everyone; the searches are theirs.
  matches: async () => {
    const rows = await restAll(
      `/user_matches?select=listing_id,searches,listing:listings!inner(${LISTING_COLS})` +
        `&listing.status=in.(active,reserved)&order=listing_id.asc`,
    );
    const listings = ownTriage(rows.map((r) => r.listing));
    return rows.map((r, i) => ({
      ...listings[i],
      searches: r.searches || [],
      is_match: true,
    }));
  },
  // One page of the All listings table (Issue #182): the database filters, sorts and counts; every row
  // carries `total`, the number of rows matching the filters. `is_match` is "matches MY searches".
  allListingsPage: async ({
    hood,
    site,
    match,
    sort,
    dir,
    limit,
    offset,
    filters,
  }) => {
    const rows = await rest("/rpc/all_listings_page", {
      method: "POST",
      body: {
        ...(Object.keys(filters).length ? { p_filters: filters } : {}),
        p_hood: hood && hood !== NO_HOOD_FILTER ? hood : null,
        p_no_hood: hood === NO_HOOD_FILTER,
        p_site: site ? Number(site) : null,
        p_match: match || "",
        p_sort: sort,
        p_dir: dir,
        p_limit: limit,
        p_offset: offset,
      },
    });
    if (!Array.isArray(rows))
      throw new ApiError("Could not read the listings", 500);
    return rows;
  },
  // Neighborhood x site counts for the filter lists (one small request).
  listingFacets: async () => {
    const rows = await rest("/rpc/listing_facets", {
      method: "POST",
      body: {},
    });
    if (!Array.isArray(rows))
      throw new ApiError("Could not read the filters", 500);
    return rows;
  },
  // Several listings by id, for the Compare page (Issue #376); the order is the caller's to restore.
  listingsByIds: async (ids) => {
    const clean = [...new Set(ids)].filter((id) => Number.isInteger(id));
    if (!clean.length) return [];
    return ownTriage(
      await rest(`/listings?select=${LISTING_COLS}&id=in.(${clean.join(",")})`),
    );
  },
  listing: async (id) => {
    const rows = ownTriage(
      await rest(
        `/listings?select=${LISTING_COLS}&id=eq.${encodeURIComponent(id)}`,
      ),
    );
    return rows[0] || null;
  },
  pricePoints: (id) =>
    rest(`/price_points?listing_id=eq.${encodeURIComponent(id)}&order=at.asc`),
  // The price history of a page of cards in few requests (Issue #373): Map id -> points, oldest first. An empty Map
  // when it fails: the cards then simply show no sparkline.
  pricePointsFor: async (ids) => {
    const out = new Map();
    const unique = [...new Set(ids)].filter((id) => Number.isInteger(id));
    for (let i = 0; i < unique.length; i += 150) {
      const chunk = unique.slice(i, i + 150);
      const rows = await rest(
        `/price_points?select=listing_id,at,price,currency&listing_id=in.(${chunk.join(",")})&order=at.asc`,
      ).catch(() => []);
      for (const [id, points] of pointsByListing(rows)) out.set(id, points);
    }
    return out;
  },
  // The weekly market index per barrio, every home ("" kind), newest weeks first (Issue #234).
  marketIndex: (kind = "") =>
    restAll(
      `/market_index?kind=eq.${encodeURIComponent(kind)}&order=week_end.desc,barrio.asc`,
    ),
  // Live listings like this one (Issue #234): same barrio and rooms, surface within 20%. [] when it fails.
  comparables: async (m) => {
    const q = [
      `neighborhood=eq.${encodeURIComponent(m.neighborhood)}`,
      `rooms=eq.${Number(m.rooms)}`,
      `m2=gte.${(Number(m.m2) * 0.8).toFixed(2)}`,
      `m2=lte.${(Number(m.m2) * 1.2).toFixed(2)}`,
      "status=in.(active,reserved)",
      "operation_type=eq.sale",
      "select=id,property_id,cost_per_m2",
      "limit=300",
    ];
    return rest(`/listings?${q.join("&")}`).catch(() => []);
  },
  // How an agency usually behaves on price (Issue #235) and where a barrio's USD/m2 sits this week. Both are
  // optional: null when the laptop has not pushed them (or the migration is not applied yet).
  // The latest MEP quote and UVA value the laptop pushed (Issue #237), as { mep, uva }: pesos and UVA on the
  // cost card. Either is missing when not pushed yet (or the table is not there).
  fxLatest: async () => {
    const rows = await rest("/fx_latest?kind=in.(mep,uva)").catch(() => []);
    return Object.fromEntries(rows.map((r) => [r.kind, r]));
  },
  agencyBehavior: async (agency) => {
    const rows = await rest(
      `/agency_behavior?agency=eq.${encodeURIComponent(agency)}`,
    ).catch(() => []);
    return rows[0] || null;
  },
  marketBarrio: async (barrio) => {
    const rows = await rest(
      `/market_index?kind=eq.&barrio=eq.${encodeURIComponent(barrio)}&order=week_end.desc&limit=1`,
    ).catch(() => []);
    return rows[0] || null;
  },
  // The Map page (Issue #227): every live listing with a point, and the ids of the signed-in person's matches.
  mapListings: () =>
    restAll(
      "/listings?select=id,lat,lon,usd_price,cost_per_m2,neighborhood,address_block,property_type," +
        "m2,rooms,operation_type,native_currency,estimate_usd,estimate_low_usd,estimate_high_usd" +
        "&lat=not.is.null&lon=not.is.null&status=in.(active,reserved)&order=id.asc",
    ),
  matchIds: async () =>
    (await restAll("/user_matches?select=listing_id")).map((r) => r.listing_id),
  // Per-site run metrics for the admin Sites page (Issue #225): the latest runs, [] when not pushed / not an admin.
  siteRunMetrics: () =>
    rest("/site_run_metrics?order=at.desc,id.desc&limit=1500").catch(() => []),
  // Per-site run metrics for the admin Sites page (Issue #225): the latest runs, [] when not pushed / not an admin.

  sites: () => rest("/sites?order=name.asc"),
  runs: () => rest("/runs?order=started_at.desc&limit=30"),
  // Which version the laptop (or the hosted runner) last pushed with, as recorded in sync_meta (Issue #180).
  syncVersion: async () => {
    const rows = await rest("/sync_meta?key=eq.app_version&select=value");
    try {
      return rows[0] ? JSON.parse(rows[0].value) : null;
    } catch {
      return null;
    }
  },
  buildVersion: () => CONFIG.build || null,
  lastPush: async () => {
    const rows = await rest("/sync_meta?key=eq.last_push_at&select=value");
    return rows[0] ? rows[0].value : null;
  },
  saveTriage: (listingId, fields) =>
    rest("/triage?on_conflict=listing_id,user_id", {
      method: "POST",
      body: { listing_id: listingId, ...fields },
      prefer: "resolution=merge-duplicates,return=representation",
    }),
  // The search criteria (the filters). Web-created rows get negative ids; a delete is a soft delete.
  searches: () => rest("/search_criteria?deleted=is.false&order=name.asc"),
  saveSearch: (id, fields) =>
    rest(`/search_criteria?id=eq.${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: fields,
      prefer: "return=minimal",
    }),
  createSearch: (fields) =>
    rest("/search_criteria", {
      method: "POST",
      body: fields,
      prefer: "return=representation",
    }),
  deleteSearch: (id) =>
    rest(`/search_criteria?id=eq.${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: { deleted: true },
      prefer: "return=minimal",
    }),
  // "Run now": the laptop's poller picks the request up (one open request at a time, enforced by the cloud).
  lastRunRequest: async () => {
    const rows = await rest("/run_requests?order=requested_at.desc&limit=1");
    return rows[0] || null;
  },
  // When a pending request was last cancelled: it still counts towards the 5-minute gap (Issue #213).
  lastCancelledRunAt: async () => {
    const rows = await rest(
      "/sync_meta?key=eq.last_cancelled_run_request_at&select=value",
    );
    return rows[0] && rows[0].value ? rows[0].value : null;
  },
  laptopLastSeen: async () => {
    const rows = await rest("/sync_meta?key=eq.last_poll_at&select=value");
    return rows[0] ? rows[0].value : null;
  },
  requestRun: () =>
    rest("/run_requests", {
      method: "POST",
      body: { status: "pending" },
      prefer: "return=representation",
    }),
  cancelRunRequest: (id) =>
    rest(`/run_requests?id=eq.${encodeURIComponent(id)}`, { method: "DELETE" }),
  requests: () => rest("/site_requests?order=requested_at.desc&limit=50"),
  allSiteRequestUrls: async () => {
    const urls = [];
    for (let offset = 0; ; offset += SITE_REQUEST_PAGE_SIZE) {
      const rows = await rest(
        `/site_requests?select=url&order=id.asc&offset=${offset}&limit=${SITE_REQUEST_PAGE_SIZE}`,
      );
      if (!Array.isArray(rows))
        throw new ApiError("Could not read the full request history", 500);
      urls.push(...rows.map((row) => row.url));
      if (rows.length < SITE_REQUEST_PAGE_SIZE) return urls;
    }
  },
  requestSite: (url, note) =>
    rest("/site_requests", {
      method: "POST",
      body: { url, note },
      prefer: "return=representation",
    }),
  requestSites: (requests) =>
    rest("/site_requests", {
      method: "POST",
      body: requests,
      prefer: "return=representation",
    }),
  decideRequest: (id, decision) =>
    rest(`/site_requests?id=eq.${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: {
        decision,
        decided_at: decision ? new Date().toISOString() : null,
      },
      prefer: "return=minimal",
    }),
  // Admin = the owner or a portal admin (Issue #162). The database enforces it; this only hides controls.
  isAdmin: async () =>
    (await rest("/rpc/is_admin", { method: "POST", body: {} })) === true,
  // The owner's searches and notes mirror the laptop, so "Delete my data" is for members only (Issue #166).
  isOwner: async () =>
    (await rest("/rpc/is_pw_owner", { method: "POST", body: {} })) === true,
  // Removes my triage, searches, matches and state; detaches my site requests. Returns the counts.
  deleteMyData: () => rest("/rpc/delete_my_data", { method: "POST", body: {} }),
  // The signed-in person's visit state (Issue #159): when they last opened Matches and the baseline before it.
  userState: async () => {
    const rows = await rest(
      "/user_state?select=last_visit_at,previous_visit_at,prefs",
    );
    return rows[0] || null;
  },
  saveVisit: (fields) =>
    rest("/user_state?on_conflict=user_id", {
      method: "POST",
      body: fields,
      prefer: "resolution=merge-duplicates,return=minimal",
    }),
  // How many of my open matches are newer than `since` (the badge on the Matches tab, Issue #164).
  newMatchesSince: async (since) => {
    if (!since) return 0;
    const n = await rest("/rpc/new_matches_since", {
      method: "POST",
      body: { p_since: since.toISOString() },
    });
    return Number(n) || 0;
  },
  // {listing_id: latest price drop time} among MY matches.
  priceDrops: async () => {
    const rows = await rest("/rpc/my_price_drops", {
      method: "POST",
      body: {},
    });
    return new Map(
      (Array.isArray(rows) ? rows : []).map((r) => [
        r.listing_id,
        r.dropped_at,
      ]),
    );
  },
  proposals: () =>
    rest("/config_proposals?status=eq.pending&order=created_at.desc"),
  decideProposal: (id, decision) =>
    rest(`/config_proposals?id=eq.${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: {
        decision,
        decided_at: decision ? new Date().toISOString() : null,
      },
      prefer: "return=minimal",
    }),
  withdrawRequest: (id) =>
    rest(`/site_requests?id=eq.${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
};
