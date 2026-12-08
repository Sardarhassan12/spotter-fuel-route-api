"""Settings shared by every environment.

Every value that differs between machines comes from the environment (twelve-factor);
see .env.example for the documented list.
"""

from pathlib import Path

import environ
from django.utils.csp import CSP

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env", overwrite=False)

SECRET_KEY = env.str("DJANGO_SECRET_KEY", default="")
SECRET_KEY_FALLBACKS = env.list("DJANGO_SECRET_KEY_FALLBACKS", default=[])
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.staticfiles",
    "rest_framework",
    "apps.stations",
    "apps.planner",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # WhiteNoise answers static files itself, already compressed, before GZip runs.
    "whitenoise.middleware.WhiteNoiseMiddleware",
    # Plans are 20 to 80 KB of JSON (mostly route geometry) and shrink about 4x. BREACH
    # needs a secret reflected beside attacker input; there are no cookies, CSRF tokens
    # or sessions here, so compressing these responses leaks nothing.
    "django.middleware.gzip.GZipMiddleware",
    "common.middleware.RequestIdMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.template.context_processors.csp",
            ],
        },
    },
]

DATABASES = {
    "default": env.db("DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}"),
}
if DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3":
    # WAL lets readers continue while an import writes; the busy timeout covers the
    # short window where a request reads during the import's final commit.
    DATABASES["default"]["OPTIONS"] = {
        "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;",
        "timeout": 20,
    }
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

CACHES = {"default": env.cache("CACHE_URL", default="locmemcache://")}
if CACHES["default"]["BACKEND"].endswith("LocMemCache"):
    # Django's default of 300 entries evicted most plans in a 400-request test.
    CACHES["default"].setdefault("OPTIONS", {})["MAX_ENTRIES"] = env.int(
        "LOCMEM_MAX_ENTRIES", default=5000
    )
WEB_CONCURRENCY = env.int("WEB_CONCURRENCY", default=1)

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

DATA_UPLOAD_MAX_MEMORY_SIZE = env.int("MAX_REQUEST_BYTES", default=16 * 1024)

SECURE_CONTENT_TYPE_NOSNIFF = True
# OpenStreetMap refuses tile requests without a Referer, so no-referrer is not an option.
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
SECURE_CSP = {
    "default-src": [CSP.NONE],
    "script-src": [CSP.SELF, CSP.NONCE],
    "style-src": [CSP.SELF, CSP.NONCE],
    "img-src": [CSP.SELF, "https://tile.openstreetmap.org"],
    "connect-src": [CSP.SELF],
    "base-uri": [CSP.NONE],
    "form-action": [CSP.NONE],
    "frame-ancestors": [CSP.NONE],
}

REST_FRAMEWORK = {
    # None would make DRF trust the whole X-Forwarded-For header as the client identity,
    # which lets anyone dodge the throttle by sending a fake header.
    "NUM_PROXIES": env.int("TRUSTED_PROXY_COUNT", default=0),
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "UNAUTHENTICATED_USER": None,
    "DEFAULT_PARSER_CLASSES": ["apps.planner.api.parsers.StrictJSONParser"],
    "DEFAULT_PERMISSION_CLASSES": ["apps.planner.api.permissions.OptionalApiKey"],
    "DEFAULT_THROTTLE_RATES": {"plans": env.str("THROTTLE_PLANS", default="30/min")},
    "EXCEPTION_HANDLER": "apps.planner.api.errors.problem_exception_handler",
}

LOG_LEVEL = env.str("LOG_LEVEL", default="INFO")
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "request_id": {"()": "common.logging.RequestIdFilter"},
        "omit_map_paths": {"()": "common.logging.OmitMapPathsFilter"},
    },
    "formatters": {"json": {"()": "common.logging.JsonFormatter"}},
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "json",
            "filters": ["request_id", "omit_map_paths"],
        },
    },
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        # 4xx answers are logged by our own exception handler without the raw input.
        "django.request": {"handlers": ["console"], "level": "ERROR", "propagate": False},
        "django.server": {"handlers": ["console"], "level": "INFO", "propagate": False},
        # httpx logs every URL at INFO, and routing URLs carry coordinates.
        "httpx": {"level": "WARNING"},
        "httpcore": {"level": "WARNING"},
    },
}

# Sent on every outbound request; Nominatim and the OSRM demo ask for an identifying agent.
HTTP_USER_AGENT = env.str(
    "HTTP_USER_AGENT", default="spotter-fuel-route/1.0 (alihassan.dev00@gmail.com)"
)

ROUTING = {
    # auto: OpenRouteService when ORS_API_KEY is set, otherwise the keyless OSRM demo.
    "PROVIDER": env.str("ROUTING_PROVIDER", default="auto"),
    "ORS_API_KEY": env.str("ORS_API_KEY", default=""),
    "ORS_BASE_URL": env.str("ORS_BASE_URL", default="https://api.heigit.org/openrouteservice"),
    "ORS_AVOID_BORDERS": env.bool("ORS_AVOID_BORDERS", default=True),
    "OSRM_BASE_URL": env.str("OSRM_BASE_URL", default="https://router.project-osrm.org"),
    "SNAP_RADIUS_METERS": env.int("SNAP_RADIUS_METERS", default=10_000),
    "CONNECT_TIMEOUT_SECONDS": env.float("HTTP_CONNECT_TIMEOUT_SECONDS", default=3.0),
    "READ_TIMEOUT_SECONDS": env.float("HTTP_READ_TIMEOUT_SECONDS", default=10.0),
    # Our own ceiling, below the ORS free tier (40 a minute, 2,000 a day).
    "BUDGET_PER_MINUTE": env.int("ORS_BUDGET_PER_MINUTE", default=35),
    "BUDGET_PER_DAY": env.int("ORS_BUDGET_PER_DAY", default=1900),
}

FUEL = {
    "MAX_RANGE_MILES": env.int("VEHICLE_MAX_RANGE_MILES", default=500),
    "MPG": env.int("VEHICLE_MPG", default=10),
    "DEFAULT_START_FUEL_MILES": env.int("DEFAULT_START_FUEL_MILES", default=500),
    # Arrive with this much left; 0 matches "range 500", 50 is a realistic margin.
    "RESERVE_MILES": env.int("RESERVE_MILES", default=0),
    "CORRIDOR_BASE_MILES": env.float("CORRIDOR_BASE_MILES", default=2.0),
    "CORRIDOR_MAX_UNCERTAINTY_MILES": env.float("CORRIDOR_MAX_UNCERTAINTY_MILES", default=10.0),
    "POSITION_MARGIN_CAP_MILES": env.float("POSITION_MARGIN_CAP_MILES", default=10.0),
    "PASS_SPLIT_MILES": env.float("PASS_SPLIT_MILES", default=20.0),
    "STOP_CONFIDENCE_MIN": env.str("STOP_CONFIDENCE_MIN", default="medium"),
    "COORD_PRECISION": 2,
    "GEOMETRY_SIMPLIFY_DEGREES": env.float("GEOMETRY_SIMPLIFY_DEGREES", default=0.0005),
    # Miles in Canada or Mexico before a route counts as leaving the US. Above the
    # border outline's error at river crossings (Detroit, Niagara, El Paso), far below
    # a real shortcut abroad (Ontario is about 230 miles).
    "OUTSIDE_USA_WARN_MILES": 10.0,
}

PLANNER = {
    # Falls back to SECRET_KEY; a separate key lets plan ids survive a secret rotation.
    "PLAN_ID_SECRET": env.str("PLAN_ID_SECRET", default=""),
    "API_KEYS": env.list("API_KEYS", default=[]),
    "ROUTE_CACHE_TTL": env.int("ROUTE_CACHE_TTL_SECONDS", default=86_400),
    "PLAN_CACHE_TTL": env.int("PLAN_CACHE_TTL_SECONDS", default=86_400),
    "MAP_TOKEN_MAX_AGE": env.int("MAP_TOKEN_MAX_AGE_SECONDS", default=7 * 86_400),
}
