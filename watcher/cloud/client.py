"""Minimal PostgREST client for Supabase, using the service_role key.

The service_role key bypasses row-level security, so it lives only in the
laptop's .env (PW_SUPABASE_SERVICE_KEY) and is never sent to the web viewer.
"""
import time

import httpx
from django.conf import settings

CHUNK = 500  # rows per upsert request
# Waits before retrying a request whose connection dropped (Issue #365): a TLS record corrupted in transit
# (SSLV3_ALERT_BAD_RECORD_MAC on a flaky Wi-Fi, a VPN or an HTTPS-inspecting antivirus), a reset or a timeout.
# The broken connection leaves the pool, so each retry opens a fresh one. Only idempotent requests retry.
RETRY_DELAYS = (2, 5, 15)


class CloudError(RuntimeError):
    pass


class CloudNotConfigured(CloudError):
    pass


def is_configured():
    cfg = settings.WATCHER
    return bool(cfg.get("SUPABASE_URL") and cfg.get("SUPABASE_SERVICE_KEY"))


class CloudClient:
    def __init__(self, url=None, service_key=None, transport=None, timeout=30.0):
        cfg = settings.WATCHER
        url = (url or cfg.get("SUPABASE_URL") or "").rstrip("/")
        key = service_key or cfg.get("SUPABASE_SERVICE_KEY") or ""
        if not (url and key):
            raise CloudNotConfigured(
                "Cloud sync is not configured: set PW_SUPABASE_URL and PW_SUPABASE_SERVICE_KEY in .env")
        # New-style keys (sb_secret_...) are not JWTs: Supabase wants them in
        # `apikey` only. Legacy service_role JWTs also go in Authorization.
        headers = {"apikey": key}
        if not key.startswith("sb_"):
            headers["Authorization"] = f"Bearer {key}"
        self._http = httpx.Client(base_url=f"{url}/rest/v1", timeout=timeout, transport=transport,
                                  headers=headers)

    def close(self):
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _send(self, method, path, retry=True, **kwargs):
        """One request; when ``retry`` (idempotent requests only), a transport error is retried after each of
        ``RETRY_DELAYS`` before it is raised. An HTTP error response is never retried: it is an answer."""
        delays = RETRY_DELAYS if retry else ()
        for attempt in range(len(delays) + 1):
            try:
                return self._http.request(method, path, **kwargs)
            except httpx.TransportError:
                if attempt == len(delays):
                    raise
                time.sleep(delays[attempt])
        raise AssertionError("unreachable")

    def _check(self, resp):
        if resp.status_code >= 400:
            raise CloudError(f"{resp.request.method} {resp.request.url.path}: "
                             f"HTTP {resp.status_code} {resp.text[:300]}")
        return resp

    def upsert(self, table, rows, on_conflict="id"):
        """Insert-or-update ``rows`` (all with the same keys); returns count."""
        rows = list(rows)
        for i in range(0, len(rows), CHUNK):
            # merge-duplicates: sending the same rows twice leaves the table as once, so it may retry
            self._check(self._send(
                "POST", f"/{table}", params={"on_conflict": on_conflict}, json=rows[i:i + CHUNK],
                headers={"Prefer": "resolution=merge-duplicates,return=minimal"}))
        return len(rows)

    def insert(self, table, rows, chunk_size=CHUNK):
        """Plain insert (tables without a natural key); returns count."""
        rows = list(rows)
        for i in range(0, len(rows), chunk_size):
            self._check(self._send("POST", f"/{table}", retry=False, json=rows[i:i + chunk_size],
                                   headers={"Prefer": "return=minimal"}))     # a retry could insert twice
        return len(rows)

    def select(self, table, params=None):
        return self._check(self._send("GET", f"/{table}", params=params or {})).json()

    def update(self, table, filters, values, returning=False):
        """PATCH the rows matching ``filters``. With ``returning`` the updated rows come back, so a
        caller can tell whether its filter (e.g. ``status=eq.pending``) still matched anything; such a
        conditional update is not retried (a lost reply to one that applied would read as "taken")."""
        resp = self._check(self._send(
            "PATCH", f"/{table}", retry=not returning, params=filters, json=values,
            headers={"Prefer": "return=representation" if returning else "return=minimal"}))
        return resp.json() if returning else None

    def delete(self, table, filters):
        self._check(self._send("DELETE", f"/{table}", params=filters))

    def rpc(self, function, params=None):
        """Call a service-only Postgres RPC and return its JSON result."""
        resp = self._check(self._http.post(f"/rpc/{function}", json=params or {}))
        if not resp.content:
            return None
        return resp.json()
