"""Django settings for the Property Listing Watcher (single-user, local-only)."""
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(path):
    """Minimal .env loader (no dependency): KEY=VALUE lines into os.environ.

    Local secrets (e.g. Gmail app password) live here and are never committed.
    """
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(BASE_DIR / ".env")

# A local single-user tool can live with a public development key; once anyone else has access, set
# PW_SECRET_KEY in .env (cloud_check warns while the default is in use; Issue #167).
DEV_SECRET_KEY = "dev-local-only-not-a-secret-change-if-you-must"
SECRET_KEY = os.environ.get("PW_SECRET_KEY", "").strip() or DEV_SECRET_KEY
DEBUG = True
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "watcher",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "watcher.context_processors.app_version",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        # PW_DB_PATH lets tooling (e.g. screenshot_ui) point at a throwaway DB
        # so demo data never touches the real one.
        "NAME": os.environ.get("PW_DB_PATH") or BASE_DIR / "db.sqlite3",
        # SQLite lets one process write at a time. A command run while the scheduled crawl writes
        # waited only Django's default 5 s, then failed with "database is locked" (owner, 2026-10-10);
        # 30 s covers a crawl's write bursts. (No WAL: the shared-state checkpoint copies the file.)
        "OPTIONS": {"timeout": 30},
    }
}

AUTH_PASSWORD_VALIDATORS = []

LANGUAGE_CODE = "es-ar"
TIME_ZONE = "America/Argentina/Buenos_Aires"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Control-panel pages reuse the admin login (single-user, local).
LOGIN_URL = "/admin/login/"

# ---------------------------------------------------------------------------
# Watcher policy (guardrails live here so they are easy to audit / tune)
# ---------------------------------------------------------------------------
WATCHER = {
    # Honest, contactable User-Agent (kickstart §3.2).
    # With PW_BOT_URL (the "about this bot" page, web/bot.html on the viewer's domain) the UA links to it.
    "USER_AGENT": "PropertyWatcher/0.1 (personal use; zalogonking@gmail.com"
                  + (f"; +{os.environ['PW_BOT_URL'].strip()}" if os.environ.get("PW_BOT_URL", "").strip() else "") + ")",
    # Politeness: minimum seconds between requests to the same site.
    "REQUEST_DELAY_SECONDS": 5.0,
    "REQUEST_TIMEOUT_SECONDS": 30.0,
    "MAX_RETRIES": 3,
    # Per-site wall-clock budget. Requests already in flight finish normally;
    # crawls stop before starting another request after this deadline.
    # A catalog page whose structure is less similar than this to its usual one raises an alert (Issue #250).
    "DRIFT_MIN_SIMILARITY": 0.7,
    # Scrubbed raw pages of the last good / last failed crawl per site, kept locally to reproduce a breakage
    # (Issue #223). PW_SNAPSHOT_DIR moves the folder; PW_SNAPSHOTS=0 turns them off.
    "SNAPSHOTS": os.environ.get("PW_SNAPSHOTS", "1") != "0",
    "SNAPSHOT_DIR": os.environ.get("PW_SNAPSHOT_DIR", ""),
    "SITE_CRAWL_BUDGET_SECONDS": float(os.environ.get("PW_SITE_CRAWL_BUDGET_SECONDS", "900")),
    # Consecutive fully-successful runs a listing must be missing before
    # it is marked delisted (kickstart §5; never on a single miss).
    "DELIST_AFTER_MISSES": 3,
    # Per-crawl data-quality contract (issue #222). Small catalogs are exempt
    # from percentage-drop checks to avoid treating one listing change as an outage.
    "QUALITY_MAX_INVALID_RATE": 0.10,
    "QUALITY_MAX_DUPLICATE_RATE": 0.05,
    "QUALITY_MAX_CATALOG_DROP": 0.30,
    "QUALITY_MIN_BASELINE_FOR_DROP": 10,
    # Per-site run monitors (#222): rates use request attempts as denominator;
    # duration needs at least five previous successful runs to avoid noisy baselines.
    "QUALITY_MAX_HTTP_ERROR_RATE": 0.25,
    "QUALITY_MAX_RETRY_RATE": 0.50,
    "QUALITY_DURATION_MAX_MEDIAN_MULTIPLE": 3.0,
    "QUALITY_DURATION_MIN_BASELINE": 5,
    # Free FX source for ARS->USD (blue / MEP, NOT official).
    # Today's quotes, every kind in one response (DolarApi); history for fx_backfill (ArgentinaDatos,
    # "{casa}" = oficial / bolsa / blue). Both are public, keyless APIs (Issue #244).
    "FX_URL_ALL": "https://dolarapi.com/v1/dolares",
    "FX_HISTORY_URL": "https://api.argentinadatos.com/v1/cotizaciones/dolares/{casa}",
    # The UVA index (ARS per UVA) for the viewer's mortgage simulator (Issue #237): BCRA's public, keyless
    # "Principales variables" API, series {id} between {desde} and {hasta} (YYYY-MM-DD). 31 = UVA.
    "UVA_URL": "https://api.bcra.gob.ar/estadisticas/v4.0/monetarias/{id}?desde={desde}&hasta={hasta}",
    "UVA_BCRA_ID": 31,
    "FX_RATE_KIND": "blue",  # the kind ARS prices are converted at: "blue" or "mep"
    # Private alerting (self-notification only; never public).
    "NOTIFIER": os.environ.get("PW_NOTIFIER", "toast"),  # toast | email | none
    "SMTP_HOST": os.environ.get("PW_SMTP_HOST", "smtp.gmail.com"),
    "SMTP_PORT": int(os.environ.get("PW_SMTP_PORT", "465")),
    "SMTP_USER": os.environ.get("PW_SMTP_USER", ""),
    "SMTP_PASSWORD": os.environ.get("PW_SMTP_PASSWORD", ""),
    "ALERT_TO": os.environ.get("PW_ALERT_TO", "zalogonking@gmail.com"),
    # `cycle --shared-state` restores the cloud SQLite checkpoint over the local DB before running.
    # Only for alternating laptop + hosted runners; with Actions retired (2026-10-08) it would wipe
    # the laptop's work since the last checkpoint, so it is refused unless PW_SHARED_STATE=1.
    "SHARED_STATE_ENABLED": os.environ.get("PW_SHARED_STATE", "0") in ("1", "true", "True"),
    # Addresses geocoded with Georef after each cycle's crawl (Issue #224): a few per cycle keeps new
    # listings located; the first backfill is `manage.py geocode_listings`. 0 = off.
    "GEOCODE_PER_CYCLE": int(os.environ.get("PW_GEOCODE_PER_CYCLE", "30")),
    # Legacy *_EVERY_DAYS controls below: positive waits are capped at one hour.
    # A cycle must still start independently. Zero disables the step.
    # cycle refills the FX history (fx_backfill, 3 requests) when it is older than this; 0 = never (#244).
    "FX_BACKFILL_EVERY_DAYS": int(os.environ.get("PW_FX_BACKFILL_EVERY_DAYS", "7")),
    # cycle refreshes the UVA index (one request to the BCRA) when older than this; 0 = never (#237).
    "UVA_EVERY_DAYS": int(os.environ.get("PW_UVA_EVERY_DAYS", "1")),
    # cycle copies the local database into BACKUP_DIR (default: backups/ in the project) when the last copy is older
    # than this; 0 = never (#372). `manage.py backup_db` makes one by hand.
    "BACKUP_EVERY_DAYS": int(os.environ.get("PW_BACKUP_EVERY_DAYS", "1")),
    "BACKUP_DIR": os.environ.get("PW_BACKUP_DIR", ""),
    # The scheduled cycle applies pending database migrations itself, after a backup (#427). 0 = it stops and says so.
    "AUTO_MIGRATE": os.environ.get("PW_AUTO_MIGRATE", "1") in ("1", "true", "True"),
    # cycle retrains the valuation model (offline, CPU only) when the last run is older than this; 0 = by hand (#233).
    "VALUATION_EVERY_DAYS": int(os.environ.get("PW_VALUATION_EVERY_DAYS", "1")),
    # cycle rebuilds the weekly market index per barrio (offline) when older than this; 0 = by hand (#234).
    "MARKET_INDEX_EVERY_DAYS": int(os.environ.get("PW_MARKET_INDEX_EVERY_DAYS", "1")),
    # Instant push alerts (Issue #239): opt-in, off unless PW_PUSH names a channel.
    # "telegram", "ntfy" or "telegram,ntfy". Secrets stay in .env.
    "PUSH_CHANNELS": [c.strip().lower() for c in os.environ.get("PW_PUSH", "").split(",") if c.strip()],
    "TELEGRAM_BOT_TOKEN": os.environ.get("PW_TELEGRAM_BOT_TOKEN", ""),
    "TELEGRAM_CHAT_ID": os.environ.get("PW_TELEGRAM_CHAT_ID", ""),
    "NTFY_URL": os.environ.get("PW_NTFY_URL", "https://ntfy.sh").rstrip("/"),
    "NTFY_TOPIC": os.environ.get("PW_NTFY_TOPIC", ""),
    "NTFY_TOKEN": os.environ.get("PW_NTFY_TOKEN", ""),
    "PUSH_PRICE_DROPS": os.environ.get("PW_PUSH_PRICE_DROPS", "1") in ("1", "true", "True"),
    "PUSH_MIN_DROP_PCT": float(os.environ.get("PW_PUSH_MIN_DROP_PCT", "3")),
    "PUSH_QUIET_HOURS": os.environ.get("PW_PUSH_QUIET_HOURS", ""),     # e.g. "23-8" (local time)
    "PUSH_MAX_PER_RUN": int(os.environ.get("PW_PUSH_MAX_PER_RUN", "10")),
    "PUSH_HEARTBEAT": os.environ.get("PW_PUSH_HEARTBEAT", "0") in ("1", "true", "True"),
    # Roster sites `cycle` checks by itself after each scheduled run, and the seconds it may spend on them
    # (services/roster_sweep, Issue #423). 0 = off.
    "ROSTER_SWEEP_PER_CYCLE": int(os.environ.get("PW_ROSTER_SWEEP_PER_CYCLE", "5")),
    "ROSTER_SWEEP_SECONDS": int(os.environ.get("PW_ROSTER_SWEEP_SECONDS", "900")),
    # Cloud copy for the web viewer (Supabase). The service_role key bypasses
    # row-level security: it stays in .env on this laptop only.
    "SUPABASE_URL": os.environ.get("PW_SUPABASE_URL", "").rstrip("/"),
    "SUPABASE_SERVICE_KEY": os.environ.get("PW_SUPABASE_SERVICE_KEY", ""),
    # E-mails allowed to read the cloud copy (comma-separated); synced to
    # public.viewers, which every row-level-security policy checks.
    "VIEWER_EMAILS": [e.strip().lower() for e in os.environ.get("PW_VIEWER_EMAILS", "").split(",")
                      if e.strip()],
    # The person whose filters and triage this laptop mirrors (Issue #156): their e-mail in Supabase Auth.
    # Blank = the first of VIEWER_EMAILS.
    "OWNER_EMAIL": os.environ.get("PW_OWNER_EMAIL", "").strip().lower(),
    # Where the people you invited open the web viewer (the link in their e-mail digest, Issue #164).
    "WEB_URL": os.environ.get("PW_WEB_URL", "").rstrip("/"),
    # Base URL of the local UI, for "open in the app" links in alerts.
    "APP_URL": os.environ.get("PW_APP_URL", "http://127.0.0.1:8000").rstrip("/"),
    # Operational/health alerting thresholds.
    "STALE_HOURS": int(os.environ.get("PW_STALE_HOURS", "24")),  # no success in N hours
    "FX_STALE_DAYS": int(os.environ.get("PW_FX_STALE_DAYS", "3")),  # cached rate too old
    "HEARTBEAT_ENABLED": os.environ.get("PW_HEARTBEAT", "0") in ("1", "true", "True"),
    # Observation retention (prune_observations): keep at least N per listing AND
    # anything newer than the window; never the latest is removed regardless.
    "RETAIN_OBSERVATIONS_MIN": int(os.environ.get("PW_RETAIN_MIN", "10")),
    "RETAIN_OBSERVATIONS_DAYS": int(os.environ.get("PW_RETAIN_DAYS", "550")),  # ~18 months
    # Run history (WatchRun/SiteRun) kept this long by prune_observations.
    "RETAIN_RUNS_DAYS": int(os.environ.get("PW_RETAIN_RUNS_DAYS", "180")),
}

# Structured logs (Issue #225): JSON lines in logs/watcher.jsonl, rotating. PW_LOG_JSON=0 turns them off; PW_LOG_DIR moves
# the folder. Never while the test suite runs (it must not write into the repo).
from watcher.logs import log_config  # noqa: E402

LOGGING = log_config(
    os.environ.get("PW_LOG_DIR") or BASE_DIR / "logs",
    enabled=os.environ.get("PW_LOG_JSON", "1") != "0" and "pytest" not in sys.modules)
