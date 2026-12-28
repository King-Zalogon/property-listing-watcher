"""A local, offline stand-in for the Supabase project the web viewer uses.

Runs a throwaway Postgres (with Supabase's roles and ``auth.*`` helpers
stubbed), applies ``supabase/migrations/*.sql``, starts PostgREST on top, and
fronts both with a small gateway that speaks the slice of Supabase's HTTP API
the project uses:

- ``/rest/v1/*``            -> PostgREST (``apikey`` header accepted as the bearer)
- ``/auth/v1/token``        -> password / refresh-token sign-in for test users
- ``/auth/v1/user``, ``/auth/v1/logout``
- anything else             -> static files from ``web/`` (+ a generated ``config.js``)

So sync code, row-level security and the web viewer are exercised against
real Postgres + PostgREST, with no Supabase account, network or Docker.
Needs the ``postgres``/``initdb``/``pg_ctl`` binaries (PG_BIN or
/usr/lib/postgresql/*/bin) and a ``postgrest`` binary (POSTGREST_BIN or PATH).
"""
import base64
import glob
import gzip
import hashlib
import hmac
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MIGRATIONS = REPO / "supabase" / "migrations"
WEB_DIR = REPO / "web"
JWT_SECRET = "local-dev-jwt-secret-at-least-32-characters-long"

# Supabase's built-in roles and auth helpers, reduced to what the schema uses.
_BOOTSTRAP_SQL = """
create role anon nologin noinherit;
create role authenticated nologin noinherit;
create role service_role nologin noinherit bypassrls;
create role authenticator login noinherit;
grant anon, authenticated, service_role to authenticator;
create schema auth;
grant usage on schema auth to anon, authenticated, service_role;
create function auth.jwt() returns jsonb language sql stable as $$
  select coalesce(nullif(current_setting('request.jwt.claims', true), ''), '{}')::jsonb
$$;
create function auth.uid() returns uuid language sql stable as $$
  select nullif(auth.jwt() ->> 'sub', '')::uuid
$$;
create function auth.role() returns text language sql stable as $$
  select auth.jwt() ->> 'role'
$$;
-- The slice of Supabase Auth's users table the app relies on (owner lookup, ON DELETE CASCADE).
create table auth.users (
  id uuid primary key, email text unique, created_at timestamptz not null default now()
);
"""


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def sign_jwt(claims, secret=JWT_SECRET, ttl=3600):
    """HS256 JWT (what Supabase's legacy anon/service keys and sessions are)."""
    now = int(time.time())
    payload = {"iat": now, "exp": now + ttl, **claims}
    head = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    body = _b64(json.dumps(payload).encode())
    sig = hmac.new(secret.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{_b64(sig)}"


EXE = ".exe" if os.name == "nt" else ""


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _pg_bin():
    explicit = os.environ.get("PG_BIN")
    if explicit:
        return Path(explicit)
    portable = REPO / ".tools" / "pgsql" / "bin"  # scripts/setup-local-stack.ps1 (Windows)
    if (portable / f"initdb{EXE}").exists():
        return portable
    candidates = sorted(glob.glob("/usr/lib/postgresql/*/bin"), reverse=True)
    if candidates:
        return Path(candidates[0])
    found = shutil.which("initdb")
    return Path(found).parent if found else None


def _tool(name):
    """A Postgres client/server binary: next to initdb when we know where that is, else on PATH."""
    pg = _pg_bin()
    return str(pg / f"{name}{EXE}") if pg and (pg / f"{name}{EXE}").exists() else name


def _postgrest_bin():
    local = REPO / ".tools" / f"postgrest{EXE}"  # scripts/get-postgrest.sh, scripts/setup-local-stack.ps1
    return (os.environ.get("POSTGREST_BIN") or shutil.which("postgrest")
            or (str(local) if local.exists() else None))


def available():
    """(ok, reason): whether the binaries the emulator needs are installed."""
    pg = _pg_bin()
    if pg is None or not (pg / f"initdb{EXE}").exists():
        return False, "Postgres server binaries not found (set PG_BIN)"
    if not _postgrest_bin():
        return False, "postgrest binary not found (set POSTGREST_BIN)"
    return True, ""


_TEMPLATES = {}                   # template key -> data directory of a stopped, migrated cluster
_TEMPLATE_LOCK = threading.Lock()


def _migrations_fingerprint():
    """Changes when a migration file is added or edited, so a long-lived process never reuses a stale
    template (web_dev, a test session editing a migration)."""
    h = hashlib.sha256()
    for path in sorted(MIGRATIONS.glob("*.sql")):
        h.update(path.name.encode())
        h.update(path.read_bytes())
    return h.hexdigest()


def _copy_cluster(src, dest):
    """Copy a stopped cluster's data directory, keeping owner and modes (postgres insists on both)."""
    if os.name == "nt":
        shutil.copytree(src, dest)
    else:
        subprocess.run(["cp", "-a", src, dest], check=True, capture_output=True)


def _build_template(users):
    """Initialize and migrate a cluster once, stop it cleanly and keep its data directory. Removed at
    interpreter exit. Copying it (~0.1 s) replaces initdb + every migration (~1.3 s) per stack."""
    import atexit

    stack = LocalSupabase(users=users, serve_web=False)
    stack._tmp = tempfile.mkdtemp(prefix="pw-supabase-template-")
    try:
        stack._start_postgres()
        stack._bootstrap()
        data = f"{stack._tmp}/data"
        subprocess.run(stack._as_user([_tool("pg_ctl"), "-D", data, "-m", "fast", "-w", "stop"]),
                       check=True, capture_output=True)
        for proc in stack._procs:
            proc.wait(timeout=10)
        stack._procs = []
    except BaseException:
        stack.__exit__(None, None, None)
        raise
    atexit.register(shutil.rmtree, stack._tmp, ignore_errors=True)
    return data


class LocalSupabase:
    """Context manager: ``with LocalSupabase() as sb: sb.url, sb.anon_key ...``"""

    def __init__(self, users=None, serve_web=True, port=None, pre_migration_sql=None, before_migration=None):
        # email -> password for the fake auth endpoint.
        self.users = dict(users or {"viewer@example.com": "viewer-pass"})
        self.serve_web = serve_web
        # Without an explicit port the gateway binds port 0 itself when it starts (Issue #401): a port
        # chosen here and bound seconds later, after Postgres and PostgREST, can be taken in between.
        self.port = port
        self.pre_migration_sql = pre_migration_sql
        # {migration file name: SQL run just before that migration}, to seed rows a migration must backfill.
        self.before_migration = dict(before_migration or {})
        self.url = f"http://127.0.0.1:{port}" if port else None
        self.anon_key = sign_jwt({"role": "anon", "iss": "local"}, ttl=10 * 365 * 86400)
        self.service_key = sign_jwt({"role": "service_role", "iss": "local"}, ttl=10 * 365 * 86400)
        self._tmp = None
        self._pg_port = _free_port()
        self._rest_port = _free_port()
        self._procs = []
        self._httpd = None

    # -- lifecycle ------------------------------------------------------------
    def __enter__(self):
        ok, reason = available()
        if not ok:
            raise RuntimeError(reason)
        self._tmp = tempfile.mkdtemp(prefix="pw-supabase-")
        try:
            template = self._template()
            if template:
                self._start_postgres(from_template=template)
            else:
                self._start_postgres()
                self._bootstrap()
            self._start_postgrest()
            self._start_gateway()
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *exc):
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
        for proc in reversed(self._procs):
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        if self._tmp and (Path(self._tmp) / "data" / "postmaster.pid").exists():
            subprocess.run([_tool("pg_ctl"), "-D", f"{self._tmp}/data", "-m", "immediate",
                            "stop"], capture_output=True)
        if self._tmp:
            shutil.rmtree(self._tmp, ignore_errors=True)

    # -- a migrated cluster, built once per process and copied (Issue #312) --------------------------
    def _template_key(self):
        """Clusters that differ only in data a test adds later share one migrated template. A stack
        that seeds rows before or between migrations builds its own, as before."""
        if self.pre_migration_sql or self.before_migration:
            return None
        return tuple(sorted(self.users)), _migrations_fingerprint()

    def _template(self):
        """The data directory of a stopped, migrated cluster with this stack's accounts, or None."""
        key = self._template_key()
        if key is None:
            return None
        with _TEMPLATE_LOCK:
            if key not in _TEMPLATES:
                _TEMPLATES[key] = _build_template(self.users)
        return _TEMPLATES[key]

    def _start_postgres(self, from_template=None):
        data = f"{self._tmp}/data"
        env = {**os.environ, "LC_ALL": "C" if os.name == "nt" else "C.UTF-8"}
        # initdb/postgres refuse to run as root; drop to "nobody" when needed.
        self._run_as = None
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self._run_as = "nobody"
            shutil.chown(self._tmp, user=self._run_as)
        if from_template:
            _copy_cluster(from_template, data)
        else:
            subprocess.run(self._as_user([_tool("initdb"), "-D", data, "-U", "postgres", "-A", "trust",
                                          "-E", "UTF8", "--no-sync"]
                                         + (["--locale=C"] if os.name == "nt" else [])),
                           check=True, capture_output=True, env=env)
        sockets = [] if os.name == "nt" else ["-c", f"unix_socket_directories={self._tmp}"]
        proc = subprocess.Popen(
            self._as_user([_tool("postgres"), "-D", data, "-p", str(self._pg_port),
                           "-c", "listen_addresses=127.0.0.1", *sockets, "-c", "fsync=off"]),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
        self._procs.append(proc)
        self._wait_postgres(proc)

    def _wait_postgres(self, proc, timeout=90):
        """A listening socket can still reject bootstrap connections during recovery (#417)."""
        command = [_tool("psql"), "-X", "-w", "-h", "127.0.0.1", "-p", str(self._pg_port),
                   "-U", "postgres", "-d", "postgres", "-v", "ON_ERROR_STOP=1", "-c", "SELECT 1"]
        deadline = time.monotonic() + timeout
        last_error = ""
        while (remaining := deadline - time.monotonic()) > 0:
            if proc.poll() is not None:
                raise RuntimeError("postgres exited during startup")
            try:
                result = subprocess.run(command, capture_output=True, text=True, timeout=remaining)
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("postgres readiness probe timed out") from exc
            if result.returncode == 0:
                return
            last_error = result.stderr.strip()
            if result.returncode != 2:  # psql reserves 2 for a lost or unavailable connection.
                raise RuntimeError(f"postgres readiness probe failed: {last_error}")
            time.sleep(max(0, min(0.1, deadline - time.monotonic())))
        raise RuntimeError(f"postgres readiness probe timed out: {last_error}")

    def _as_user(self, cmd):
        return ["runuser", "-u", self._run_as, "--", *cmd] if self._run_as else cmd

    def psql(self, sql, role=None, claims=None):
        """Run SQL as ``postgres`` (or under ``role`` with JWT ``claims``); returns stdout."""
        script = ""
        if role:
            script += f"set role {role};\n"
        if claims is not None:
            script += f"select set_config('request.jwt.claims', '{json.dumps(claims)}', false);\n"
        script += sql
        out = subprocess.run(
            [_tool("psql"), "-h", "127.0.0.1", "-p", str(self._pg_port), "-U", "postgres", "-d", "postgres",
             "-v", "ON_ERROR_STOP=1", "-qAt", "-f", "-"],
            input=script, capture_output=True, text=True, encoding="utf-8")
        if out.returncode != 0:
            raise RuntimeError(out.stderr.strip())
        return out.stdout.strip()

    def _bootstrap(self):
        self.psql(_BOOTSTRAP_SQL)
        if self.pre_migration_sql:
            self.psql(self.pre_migration_sql)
        for email in self.users:
            self.add_account(email)
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if path.name in self.before_migration:
                self.psql(self.before_migration[path.name])
            self.psql(path.read_text(encoding="utf-8"))

    def _start_postgrest(self):
        conf = Path(self._tmp) / "postgrest.conf"
        conf.write_text(
            f'db-uri = "postgres://authenticator@127.0.0.1:{self._pg_port}/postgres"\n'
            'db-schemas = "public"\n'
            'db-anon-role = "anon"\n'
            f'jwt-secret = "{JWT_SECRET}"\n'
            f"server-port = {self._rest_port}\n"
            'server-host = "127.0.0.1"\n'
            'log-level = "crit"\n')
        env = dict(os.environ)
        pg = _pg_bin()
        if os.name == "nt" and pg:   # the Windows PostgREST build loads libpq.dll from the Postgres bin folder
            env["PATH"] = f"{pg}{os.pathsep}{env.get('PATH', '')}"
        proc = subprocess.Popen([_postgrest_bin(), str(conf)], env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._procs.append(proc)
        self._wait_port(self._rest_port, proc, "postgrest")
        # PostgREST answers before its schema cache is loaded; wait for a 2xx.
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self._rest_port}/", timeout=5)
                return
            except OSError:            # URLError, ConnectionError and a socket TimeoutError under load are all OSError
                time.sleep(0.2)
        raise RuntimeError("postgrest did not become ready")

    def _start_gateway(self):
        stack = self

        class Handler(_GatewayHandler):
            sb = stack

        self._httpd = ThreadingHTTPServer(("127.0.0.1", self.port or 0), Handler)
        self.port = self._httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()

    @staticmethod
    def _wait_port(port, proc, name, timeout=90):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"{name} exited during startup")
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    return
            time.sleep(0.1)
        raise RuntimeError(f"{name} did not start")

    def add_account(self, email):
        """Record ``email`` in ``auth.users`` (the fake sign-in only needs ``self.users``)."""
        self.psql(f"insert into auth.users (id, email) values ('{_uuid_for(email)}', '{email.lower()}') "
                  "on conflict do nothing;")

    # -- helpers for tests / dev ---------------------------------------------
    def session_for(self, email):
        return sign_jwt({"role": "authenticated", "email": email, "sub": _uuid_for(email),
                         "aud": "authenticated"})

    def rest(self, email=None):
        """An httpx client for PostgREST, signed in as ``email`` (a web viewer), or as ``service_role``
        (the laptop) when ``email`` is None. Close it, or use it as a context manager."""
        import httpx
        token = self.session_for(email) if email else self.service_key
        return httpx.Client(base_url=f"{self.url}/rest/v1",
                            headers={"apikey": self.anon_key, "Authorization": f"Bearer {token}"})

    def config_js(self):
        from watcher.version import get_version
        return ("window.PW_CONFIG = " + json.dumps({"supabaseUrl": self.url, "anonKey": self.anon_key,
                                                    "build": {**get_version(), "env": "emulator"}}) + ";\n")


def _uuid_for(email):
    h = hashlib.md5(email.lower().encode()).hexdigest()
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"


def user_id_for(email):
    """The ``auth.uid()`` the emulator gives ``email`` (what per-user rows are keyed on)."""
    return _uuid_for(email)


class _GatewayHandler(BaseHTTPRequestHandler):
    sb = None  # set per stack
    protocol_version = "HTTP/1.1"
    # Headers and body are separate writes. On reused HTTP/1.1 sockets,
    # Nagle can hold a small body until the delayed header ACK (~40 ms).
    disable_nagle_algorithm = True

    def log_message(self, *args):
        pass

    def _send(self, status, body=b"", ctype="application/json", extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status, obj):
        self._send(status, json.dumps(obj).encode())

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else b""

    def do_GET(self):
        self._route()

    def do_HEAD(self):
        self._route()

    def do_POST(self):
        self._route()

    def do_PATCH(self):
        self._route()

    def do_DELETE(self):
        self._route()

    def _route(self):
        path = urllib.parse.urlsplit(self.path).path
        if path.startswith("/rest/v1"):
            return self._proxy_rest()
        if path.startswith("/auth/v1"):
            return self._auth(path)
        return self._static(path)

    def _proxy_rest(self):
        split = urllib.parse.urlsplit(self.path)
        target = f"http://127.0.0.1:{self.sb._rest_port}{split.path[len('/rest/v1'):] or '/'}"
        if split.query:
            target += "?" + split.query
        headers = {k: v for k, v in self.headers.items()
                   if k.lower() in ("authorization", "prefer", "content-type", "accept", "range",
                                    "range-unit", "accept-profile", "content-profile")}
        if not any(k.lower() == "authorization" for k in headers) and self.headers.get("apikey"):
            headers["Authorization"] = f"Bearer {self.headers['apikey']}"
        req = urllib.request.Request(target, data=self._body() or None, headers=headers,
                                     method=self.command)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                status, body, rh = resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as err:
            status, body, rh = err.code, err.read(), err.headers
        extra = {k: v for k, v in rh.items() if k.lower() in ("content-range", "location")}
        self._send(status, body, rh.get("Content-Type", "application/json"), extra)

    def _auth(self, path):
        if path == "/auth/v1/token":
            params = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
            data = json.loads(self._body() or b"{}")
            email = None
            if params.get("grant_type") == "password":
                email = (data.get("email") or "").lower()
                if self.sb.users.get(email) != data.get("password"):
                    return self._json(400, {"error": "invalid_grant",
                                            "error_description": "Invalid login credentials"})
            elif params.get("grant_type") == "refresh_token":
                email = _refresh_email(data.get("refresh_token", ""))
                if email not in self.sb.users:
                    return self._json(400, {"error": "invalid_grant",
                                            "error_description": "Invalid Refresh Token"})
            else:
                return self._json(400, {"error": "unsupported_grant_type"})
            return self._json(200, {
                "access_token": self.sb.session_for(email), "token_type": "bearer",
                "expires_in": 3600, "refresh_token": "refresh-" + _b64(email.encode()),
                "user": {"id": _uuid_for(email), "email": email},
            })
        if path == "/auth/v1/logout":
            return self._send(204)
        if path == "/auth/v1/user":
            auth = self.headers.get("Authorization", "")
            email = _email_from_bearer(auth)
            if not email:
                return self._json(401, {"message": "invalid JWT"})
            return self._json(200, {"id": _uuid_for(email), "email": email})
        return self._json(404, {"message": "not found"})

    def _static(self, path):
        if not self.sb.serve_web:
            return self._json(404, {"message": "not found"})
        if path == "/config.js":
            return self._send(200, self.sb.config_js().encode(), "text/javascript")
        rel = path.lstrip("/") or "index.html"
        file = (WEB_DIR / rel).resolve()
        if not str(file).startswith(str(WEB_DIR.resolve())) or not file.is_file():
            file = WEB_DIR / "index.html"  # SPA fallback
        if not file.exists():
            return self._json(404, {"message": "not found"})
        extra = _vercel_headers()
        ctype = {".html": "text/html; charset=utf-8", ".js": "text/javascript",
                 ".css": "text/css", ".svg": "image/svg+xml", ".json": "application/json",
                 ".png": "image/png", ".ico": "image/x-icon", ".txt": "text/plain"}.get(
                     file.suffix, "application/octet-stream")
        body = file.read_bytes()
        if ctype.startswith(_COMPRESSIBLE) and "gzip" in (self.headers.get("Accept-Encoding") or ""):
            # Vercel compresses text assets for browsers that accept it; so does the emulator, so the
            # Lighthouse audit measures the bytes users download, not 29 KB of raw CSS (Issue #392).
            body = gzip.compress(body, compresslevel=6, mtime=0)
            extra = {**extra, "Content-Encoding": "gzip", "Vary": "Accept-Encoding"}
        self._send(200, body, ctype, extra)


_COMPRESSIBLE = ("text/", "application/json", "image/svg+xml")


def _vercel_headers():
    """The security headers production sends (vercel.json), so a CSP
    violation shows up in local tests and screenshots, not after deploy."""
    try:
        config = json.loads((REPO / "vercel.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    for rule in config.get("headers", []):
        if rule.get("source") == "/(.*)":
            return {h["key"]: h["value"] for h in rule["headers"]}
    return {}


def _refresh_email(token):
    if not token.startswith("refresh-"):
        return None
    raw = token[len("refresh-"):]
    try:
        return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode()
    except ValueError:
        return None


def _email_from_bearer(header):
    try:
        payload = header.split(" ", 1)[1].split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return claims.get("email")
    except (IndexError, ValueError):
        return None


DEMO_VIEWER = ("demo@example.com", "demo-pass")
# A second person with access (a viewer too), and someone who can sign in but has no access: the
# multi-user tests need both to prove that people only see their own data.
DEMO_MEMBER = ("ana@example.com", "ana-pass")
DEMO_STRANGER = ("stranger@example.com", "pw")
# Someone invited today: has access and no searches yet (the welcome and the first search, Issue #163).
DEMO_NEWCOMER = ("nuevo@example.com", "nuevo-pass")


_SQLITE_TEMPLATES = {}            # Django migrations fingerprint -> a migrated, empty SQLite file


def _migrated_sqlite(run, dest):
    """Put a freshly migrated, empty SQLite database at ``dest``: migrated once per process and
    copied after that (~1.3 s saved per stack, Issue #312). Schema only, so nothing time-dependent
    is reused; seed_demo still runs per stack."""
    import atexit

    h = hashlib.sha256()
    for path in sorted((REPO / "watcher" / "migrations").glob("*.py")):
        h.update(path.name.encode())
        h.update(path.read_bytes())
    key = h.hexdigest()
    with _TEMPLATE_LOCK:
        if key not in _SQLITE_TEMPLATES:
            run("migrate", "-v0")
            keep = Path(tempfile.mkdtemp(prefix="pw-sqlite-template-")) / "migrated.sqlite3"
            shutil.copyfile(dest, keep)
            atexit.register(shutil.rmtree, keep.parent, ignore_errors=True)
            _SQLITE_TEMPLATES[key] = keep
            return
    shutil.copyfile(_SQLITE_TEMPLATES[key], dest)


class DemoCloud:
    """LocalSupabase filled with the demo dataset through the real sync path.

    Seeds a throwaway SQLite DB (seed_demo), then runs ``cloud_sync --push``
    against the emulator in a subprocess, so what the web viewer shows is
    exactly what a laptop would push. ``with DemoCloud() as sb: sb.url``.
    """

    def __init__(self, empty=False, port=None):
        self.empty = empty
        self.stack = LocalSupabase(users=dict([DEMO_VIEWER, DEMO_MEMBER, DEMO_NEWCOMER, DEMO_STRANGER]), port=port)
        self._tmp = None

    def __enter__(self):
        import sys
        sb = self.stack.__enter__()
        try:
            self._tmp = tempfile.mkdtemp(prefix="pw-webdemo-")
            env = {**os.environ, "PW_DB_PATH": str(Path(self._tmp) / "demo.sqlite3"),
                   "PW_SUPABASE_URL": sb.url, "PW_SUPABASE_SERVICE_KEY": sb.service_key,
                   "PW_VIEWER_EMAILS": f"{DEMO_VIEWER[0]},{DEMO_MEMBER[0]},{DEMO_NEWCOMER[0]}",
                   "PW_NOTIFIER": "none"}
            manage = [sys.executable, str(REPO / "manage.py")]
            def run(*args):
                subprocess.run(manage + list(args), cwd=REPO, env=env, check=True,
                               capture_output=True, text=True)
            _migrated_sqlite(run, Path(env["PW_DB_PATH"]))
            if not self.empty:
                # A pending and a processed web request for the Requests page;
                # the push then adds the roster sweep's other needs-review
                # candidate (inmobiliaria-ejemplo) as a 'roster' request.
                sb.psql("insert into site_requests (url, note) values "
                        "('https://www.inmobiliaria-nueva.com.ar/', 'saw a PH in Coghlan');"
                        "insert into site_requests (url, status, result, requested_at) values "
                        "('https://propiedades-norte.com.ar/', 'needs_review', "
                        "'No known platform; listings rendered client-side.', now() - interval '2 days');"
                        # The laptop's poller checked in a minute ago and finished a run request
                        # an hour ago: the Sites page shows the Run now card in its normal state.
                        "insert into sync_meta (key, value) values ('last_poll_at', "
                        "to_char(now() at time zone 'utc' - interval '1 minute', "
                        "'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"'));"
                        "insert into run_requests (status, result, requested_at, started_at, finished_at) values "
                        "('done', 'Hakim: 40 listings checked, 2 new, 1 price changes', "
                        "now() - interval '66 minutes', now() - interval '65 minutes', now() - interval '1 hour');"
                        # The second member has her own search: Coghlan, up to USD 80k. Her matches differ
                        # from the owner's (Villa Urquiza), the catalog is the same.
                        "insert into search_criteria (user_id, name, neighborhoods, operation_type, "
                        "price_currency, price_max) values "
                        f"('{_uuid_for(DEMO_MEMBER[0])}', 'Ana: Coghlan', '{{Coghlan}}', 'sale', 'USD', 80000);")
            # Seed the laptop DB and push it in one process: one Django start instead of two.
            # (The rows above go straight to the emulator; seed_demo only writes the SQLite DB.)
            seed = ", '--empty'" if self.empty else ""
            subprocess.run([sys.executable, "-c",
                            "import django, os; os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings'); "
                            "django.setup(); from django.core.management import call_command; "
                            f"call_command('seed_demo'{seed}, verbosity=0); call_command('cloud_sync', '--push')"],
                           cwd=REPO, env=env, check=True, capture_output=True, text=True)
            if not self.empty:
                # All six feedback states, emulator only. Never sync these demo
                # messages or fictitious issue snapshots to a real project.
                statuses = ('new', 'read', 'discarded', 'planned', 'issue_created', 'completed')
                messages = (
                    'Me gustaría guardar filtros con un nombre.',
                    'El mapa podría mostrar las búsquedas guardadas.',
                    'Cambiar el tema desde la barra superior.',
                    'Comparar dos propiedades sin cambiar de página.',
                    'Ordenar los sitios por su última corrida.',
                    'Mostrar mejor el estado de las solicitudes.',
                )
                uid = _uuid_for(DEMO_VIEWER[0])
                for i, (status, message) in enumerate(zip(statuses, messages, strict=True), start=1):
                    feedback_id = f'30300000-0000-4000-8000-{i:012d}'
                    sb.psql(f"insert into public.feedback(id,user_id,submission_key,message,status) "
                            f"values('{feedback_id}','{uid}','{feedback_id}','{message}','{status}');"
                            f"insert into public.feedback_events(feedback_id,actor,action,to_status) "
                            f"values('{feedback_id}','demo-operator','demo','{status}');")
                    if status in ('issue_created', 'completed'):
                        issue_state = 'open' if status == 'issue_created' else 'closed'
                        reason = 'null' if issue_state == 'open' else "'completed'"
                        sb.psql(f"insert into public.feedback_issues(feedback_id,issue_number,state,state_reason) "
                                f"values('{feedback_id}',303,'{issue_state}',{reason});")
                sb.psql(f"insert into pw_feedback.quota(user_id,day,used) values('{uid}',"
                        "(now() at time zone 'America/Argentina/Buenos_Aires')::date,6);")
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return sb

    def __exit__(self, *exc):
        self.stack.__exit__(*exc)
        if self._tmp:
            shutil.rmtree(self._tmp, ignore_errors=True)
