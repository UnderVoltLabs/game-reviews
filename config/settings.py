"""Django settings for Undervolt Review, all read from environment variables."""

import os
import re
from datetime import timedelta
from pathlib import Path

import dj_database_url
import django_stubs_ext
from django.core.exceptions import ImproperlyConfigured

# Makes Django classes generic at runtime (ModelAdmin[Game], QuerySet[Review]...).
django_stubs_ext.monkeypatch()

BASE_DIR = Path(__file__).resolve().parent.parent


def env_str(name: str, default: str | None = None) -> str:
    """Read a required environment variable, or its default."""
    value = os.environ.get(name, default)
    if value is None or value == "":
        raise ImproperlyConfigured(f"The {name} environment variable is required.")
    return value


def env_optional(name: str) -> str:
    """Read an optional environment variable, stripped; empty when unset."""
    return os.environ.get(name, "").strip()


def env_bool(name: str, *, default: bool = False) -> bool:
    """Read a boolean environment variable (1, true, yes, on)."""
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_int(name: str, default: int, *, minimum: int = 0) -> int:
    """Read an integer environment variable, at least `minimum`."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ImproperlyConfigured(f"{name} must be an integer.") from None
    if value < minimum:
        raise ImproperlyConfigured(f"{name} must be at least {minimum}.")
    return value


ADMIN_URL_PATTERN = re.compile(r"(?:[A-Za-z0-9_-]+/)+")
# First path segments of the public site (French routes, the /en/ prefix, static and media files):
# the admin patterns come first, so an ADMIN_URL starting with one would hide public pages.
# tests/test_admin_security.py walks i18n_patterns and fails when a new prefix is missing here.
PUBLIC_URL_PREFIXES = frozenset({"en", "static", "media", "jeux", "stats", "filtres", "genres"})


def admin_url(value: str) -> str:
    """Validate the admin path: relative, slash-terminated segments of [A-Za-z0-9_-] only."""
    if not ADMIN_URL_PATTERN.fullmatch(value):
        raise ImproperlyConfigured(
            "ADMIN_URL must look like 'admin/' or 'my-secret-door/': no leading slash, "
            "a trailing slash, only letters, digits, '-' and '_' (so no '..')."
        )
    if value.split("/", 1)[0] in PUBLIC_URL_PREFIXES:
        prefixes = ", ".join(sorted(PUBLIC_URL_PREFIXES))
        raise ImproperlyConfigured(f"ADMIN_URL must not start with a public prefix ({prefixes}).")
    return value


def meta_header(name: str) -> str:
    """Turn an HTTP header name (X-Forwarded-For) into its request.META key; empty stays empty."""
    key = name.strip().upper().replace("-", "_")
    if key and not key.startswith("HTTP_") and key != "REMOTE_ADDR":
        key = f"HTTP_{key}"
    return key


def env_list(name: str, default: str = "") -> list[str]:
    """Read a comma-separated environment variable as a list."""
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


SECRET_KEY = env_str("SECRET_KEY")
DEBUG = env_bool("DEBUG")
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")

# Secret admin path (e.g. "k3x9-gestion/"); /admin/ then answers 404. Default for development.
ADMIN_URL = admin_url(env_optional("ADMIN_URL") or "admin/")

INSTALLED_APPS = [
    # django.contrib.admin, with a default site that requires a second factor (django-otp).
    "modules.accounts.admin_apps.OTPAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_htmx",
    "django_tailwind_cli",
    "django_otp",
    "django_otp.plugins.otp_totp",
    "django_otp.plugins.otp_static",
    "axes",
    "modules.accounts",
    "modules.games",
    "modules.reviews",
    "modules.catalog",
    "modules.stats",
    "modules.filters",
    "modules.tags",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    # After sessions, before common: picks the language from the /en/ URL prefix.
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # request.user.is_verified(): the session's second factor.
    "django_otp.middleware.OTPMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    # Last: turns a locked-out login into the lockout page.
    "axes.middleware.AxesMiddleware",
]

# django-axes first: it refuses a locked-out username + IP before the password is checked.
AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.template.context_processors.i18n",
                "config.context_processors.language_links",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

DATABASES = {
    "default": dj_database_url.parse(env_str("DATABASE_URL"), conn_max_age=60),
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# French is the default, served without a prefix; English lives under /en/.
LANGUAGE_CODE = "fr"
LANGUAGES = [("fr", "Français"), ("en", "English")]
LOCALE_PATHS = [BASE_DIR / "locale"]
TIME_ZONE = "Europe/Paris"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# Tailwind v4 (standalone binary): source outside STATICFILES_DIRS, output in static/css/.
TAILWIND_CLI_SRC_CSS = "frontend/tailwind.css"
TAILWIND_CLI_DIST_CSS = "css/tailwind.css"

# Two-factor admin login (django-otp, its own per-device throttling left on).
OTP_TOTP_ISSUER = "Undervolt Review"
OTP_ADMIN_HIDE_SENSITIVE_DATA = True

# Lockout after repeated failed admin logins (django-axes), per username + client IP.
AXES_FAILURE_LIMIT = env_int("ADMIN_LOGIN_FAILURE_LIMIT", 5, minimum=1)
AXES_COOLOFF_TIME = timedelta(minutes=env_int("ADMIN_LOCKOUT_MINUTES", 15, minimum=1))
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
AXES_RESET_ON_SUCCESS = True
AXES_LOCKOUT_TEMPLATE = "admin/lockout.html"
AXES_CLIENT_IP_CALLABLE = "modules.accounts.client_ip.client_ip"
# Client IP: REMOTE_ADDR unless a reverse proxy you control sets this header (e.g. X-Real-IP,
# X-Forwarded-For). Never set it without such a proxy: clients could forge their address.
CLIENT_IP_HEADER = meta_header(env_optional("CLIENT_IP_HEADER"))
TRUSTED_PROXY_COUNT = env_int("TRUSTED_PROXY_COUNT", 1, minimum=1)

# HTTPS hardening, only outside DEBUG so local development keeps working over plain HTTP.
if not DEBUG:
    SESSION_COOKIE_SECURE = env_bool("SECURE_COOKIES", default=True)
    CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
    # 0 (off) by default: ramp up (300, then 31536000) once HTTPS is confirmed to work.
    SECURE_HSTS_SECONDS = env_int("SECURE_HSTS_SECONDS", 0)
    SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool("SECURE_HSTS_INCLUDE_SUBDOMAINS")
    SECURE_HSTS_PRELOAD = env_bool("SECURE_HSTS_PRELOAD")
    SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT")
    # Behind a TLS-terminating proxy that sets it (e.g. X-Forwarded-Proto), so HTTPS is seen.
    if _proxy_ssl_header := meta_header(env_optional("SECURE_PROXY_SSL_HEADER")):
        SECURE_PROXY_SSL_HEADER = (_proxy_ssl_header, "https")

# ScreenScraper (empty values disable the feature)
SCREENSCRAPER_DEVID = env_optional("SCREENSCRAPER_DEVID")
SCREENSCRAPER_DEVPASSWORD = env_optional("SCREENSCRAPER_DEVPASSWORD")
SCREENSCRAPER_SOFTNAME = env_optional("SCREENSCRAPER_SOFTNAME")
SCREENSCRAPER_SSID = env_optional("SCREENSCRAPER_SSID")
SCREENSCRAPER_SSPASSWORD = env_optional("SCREENSCRAPER_SSPASSWORD")

# Shared by the gunicorn workers (ScreenScraper throttle and cache).
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
        "LOCATION": env_optional("CACHE_DIR") or str(BASE_DIR / "var" / "cache"),
    }
}
