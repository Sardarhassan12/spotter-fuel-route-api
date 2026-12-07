"""Production: refuses to start without real secrets and serves over TLS only."""

from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F403
from .base import CACHES, SECRET_KEY, WEB_CONCURRENCY, env

DEBUG = False

if not SECRET_KEY or SECRET_KEY.startswith("dev-only"):
    raise ImproperlyConfigured("DJANGO_SECRET_KEY must be set to a random value in production.")

if WEB_CONCURRENCY > 1 and CACHES["default"]["BACKEND"].endswith("LocMemCache"):
    # LocMem is per process: with two workers the upstream budget and the single-flight
    # lock silently double. A shared cache (Redis) is required above one worker.
    raise ImproperlyConfigured("WEB_CONCURRENCY > 1 requires a shared cache such as Redis.")

SECURE_SSL_REDIRECT = env.bool("SECURE_SSL_REDIRECT", default=True)
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=31_536_000)
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True

STORAGES = {
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# The API is stateless: no cookies, sessions or forms, and clients authenticate with a
# header, so there is nothing for CSRF protection to protect.
SILENCED_SYSTEM_CHECKS = ["security.W003"]
