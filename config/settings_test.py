"""Test settings: defaults so that `pytest` runs without a .env file.

The database is still PostgreSQL (test-only server from `docker compose up -d db-test`, port 5433);
TEST_DATABASE_URL overrides it; an exported DATABASE_URL is ignored. This file never reads `.env`.
"""

import os
from urllib.parse import urlparse

from django.core.exceptions import ImproperlyConfigured

os.environ.setdefault("SECRET_KEY", "tests-only-not-a-secret")
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", "postgres://undervolt:undervolt@localhost:5433/undervolt"
)

# Admin, HTTPS and ScreenScraper keys pinned to safe defaults, so a shell that sourced .env cannot
# change them (and no test can reach the real ScreenScraper API with real credentials).
os.environ.update(
    {
        "SCREENSCRAPER_DEVID": "",
        "SCREENSCRAPER_DEVPASSWORD": "",
        "SCREENSCRAPER_SOFTNAME": "",
        "SCREENSCRAPER_SSID": "",
        "SCREENSCRAPER_SSPASSWORD": "",
        "ADMIN_URL": "admin/",
        "ADMIN_LOGIN_FAILURE_LIMIT": "5",
        "ADMIN_LOCKOUT_MINUTES": "15",
        "CLIENT_IP_HEADER": "",
        "TRUSTED_PROXY_COUNT": "1",
        "SECURE_SSL_REDIRECT": "0",
        "SECURE_PROXY_SSL_HEADER": "",
    }
)

_test_url = urlparse(os.environ["DATABASE_URL"])
if _test_url.port in (None, 5432) or _test_url.username != "undervolt":
    raise ImproperlyConfigured(
        "Tests must use the test-only database (user undervolt, explicit port other than 5432)."
    )

from config.settings import *  # noqa: E402, F403

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
# WhiteNoise serves collected files (staticfiles/), which do not exist in tests.
MIDDLEWARE = [m for m in MIDDLEWARE if not m.startswith("whitenoise.")]  # noqa: F405
# Tests never share state through files.
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
