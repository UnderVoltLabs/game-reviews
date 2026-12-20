"""Admin lock-down: two-factor login, secret admin path, login lockout and safe settings."""

import importlib
import io
import os
import re
import runpy
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from django.conf import settings as django_settings
from django.contrib import admin
from django.contrib.auth.models import User
from django.core.exceptions import ImproperlyConfigured
from django.core.management import CommandError, call_command
from django.test import Client, RequestFactory
from django.urls import URLPattern, URLResolver, clear_url_caches, get_resolver, reverse
from django.urls.resolvers import LocalePrefixPattern
from django.utils import translation
from django_otp.admin import OTPAdminSite
from django_otp.oath import totp
from django_otp.plugins.otp_static.models import StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice
from pytest_django import Settings

import config.urls
from config.settings import PUBLIC_URL_PREFIXES, admin_url, meta_header
from modules.accounts import services
from modules.accounts.client_ip import client_ip
from tests.admin_login import login_verified

ROOT = Path(__file__).resolve().parent.parent
LOGIN_URL = "/admin/login/"
SEARCH_URL = "/admin/screenscraper/"
LOGIN_ERROR = "Identifiant, mot de passe ou code incorrect."
SECRET_PASSWORD = "Mot-de-passe-tres-secret-42"


def _owner(username: str = "owner") -> User:
    """Create the superuser the site belongs to (password "pw")."""
    return User.objects.create_superuser(username, f"{username}@example.com", "pw")


def _code(device: TOTPDevice) -> str:
    """Return the device's current 6-digit TOTP code."""
    value = totp(device.bin_key, device.step, device.t0, device.digits, device.drift)
    return str(value).zfill(device.digits)


def _wrong_code(device: TOTPDevice) -> str:
    """Return a 6-digit code that is not the device's current one."""
    return str((int(_code(device)) + 1) % 1_000_000).zfill(6)


def _login(
    client: Client, token: str, *, username: str = "owner", password: str = "pw", **extra: Any
) -> Any:
    """Post the admin login form."""
    data = {"username": username, "password": password, "otp_token": token, "next": "/admin/"}
    return client.post(LOGIN_URL, data, **extra)


def _is_admin(client: Client) -> bool:
    """Tell whether the client's session opens the admin index."""
    return client.get("/admin/").status_code == 200


# two-factor admin


def test_admin_site_requires_a_second_factor() -> None:
    """admin.site is a django-otp admin site, still under the admin namespace."""
    assert isinstance(admin.site, OTPAdminSite)
    assert reverse("admin:index") == "/admin/"


@pytest.mark.django_db
def test_password_session_without_otp_is_refused_everywhere(client: Client) -> None:
    """A superuser logged in by password only reaches neither the admin nor ScreenScraper."""
    client.force_login(_owner())

    for url in ("/admin/", SEARCH_URL, "/admin/screenscraper/vignette/3/1/"):
        response = client.get(url)
        assert response.status_code == 302
        assert response["Location"].startswith(LOGIN_URL)
    for url in ("/admin/screenscraper/importer/", "/admin/screenscraper/actualiser/1/"):
        response = client.post(url, {"screenscraper_id": 3, "system_id": 1})
        assert response.status_code == 302
        assert response["Location"].startswith(LOGIN_URL)


@pytest.mark.django_db
def test_verified_session_opens_the_admin_and_screenscraper(
    client: Client, settings: Settings
) -> None:
    """A session verified by an OTP device opens the admin and the catalog views."""
    settings.SCREENSCRAPER_DEVID = ""
    login_verified(client, _owner())

    assert _is_admin(client)
    assert client.get(SEARCH_URL).status_code == 200


@pytest.mark.django_db
def test_correct_totp_code_logs_in_once(client: Client) -> None:
    """The current TOTP code logs the owner in, and cannot be replayed in another session."""
    services.enrol_admin(username=_owner().username)
    code = _code(TOTPDevice.objects.get(user__username="owner"))

    response = _login(client, code)

    assert response.status_code == 302
    assert response["Location"] == "/admin/"
    assert _is_admin(client)
    other = Client()
    assert _login(other, code).status_code == 200
    assert not _is_admin(other)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "case", ["wrong code", "missing code", "wrong password", "unknown user", "no device"]
)
def test_every_login_failure_shows_the_same_generic_error(client: Client, case: str) -> None:
    """Bad code, bad password, unknown user or no device: one generic message, never a hint."""
    user = _owner()
    if case != "no device":
        services.enrol_admin(username=user.username)
    device = TOTPDevice.objects.filter(user=user).first()
    code = _code(device) if device else "123456"
    token = {"wrong code": _wrong_code(device) if device else "", "missing code": ""}.get(
        case, code
    )
    username = "ghost" if case == "unknown user" else "owner"
    password = "wrong" if case == "wrong password" else "pw"

    response = _login(client, token, username=username, password=password)

    html = response.content.decode()
    assert response.status_code == 200
    assert html.count(LOGIN_ERROR) == 1
    assert "Code de vérification incorrect" not in html
    assert "temporairement" not in html
    assert not _is_admin(client)


@pytest.mark.django_db
def test_password_is_never_rendered_back(client: Client) -> None:
    """After a refused code, the page does not send the typed password back."""
    user = _owner()
    user.set_password(SECRET_PASSWORD)
    user.save()
    services.enrol_admin(username="owner")

    response = _login(client, "000000", password=SECRET_PASSWORD)

    html = response.content.decode()
    assert LOGIN_ERROR in html
    assert SECRET_PASSWORD not in html
    assert re.search(r'<input[^>]*name="password"[^>]*value=', html) is None


@pytest.mark.django_db
def test_backup_code_works_once(client: Client) -> None:
    """A backup code logs in once, then is gone."""
    code = services.enrol_admin(username=_owner().username).backup_codes[0]

    assert _login(client, code).status_code == 302
    assert _is_admin(client)
    assert not StaticToken.objects.filter(token=code).exists()

    other = Client()
    assert _login(other, code).status_code == 200
    assert not _is_admin(other)


# lockout and client IP


def _fail(client: Client, times: int, *, ip: str = "10.0.0.1") -> None:
    """Post a wrong password the given number of times."""
    for _ in range(times):
        _login(client, "000000", password="wrong", REMOTE_ADDR=ip)


@pytest.mark.django_db
def test_lockout_after_repeated_password_failures(client: Client) -> None:
    """After AXES_FAILURE_LIMIT wrong passwords, even the right credentials are refused (429)."""
    services.enrol_admin(username=_owner().username)
    device = TOTPDevice.objects.get(user__username="owner")
    _fail(client, django_settings.AXES_FAILURE_LIMIT)

    response = _login(client, _code(device), REMOTE_ADDR="10.0.0.1")

    assert response.status_code == 429
    assert "Connexion bloquée" in response.content.decode()
    assert not _is_admin(client)


def test_client_ip_trusts_a_proxy_header_only_when_configured(settings: Settings) -> None:
    """A forged X-Forwarded-For is ignored by default; once configured, the proxy entry is used."""
    request = RequestFactory().get(
        "/", REMOTE_ADDR="172.18.0.5", HTTP_X_FORWARDED_FOR="6.6.6.6, 1.2.3.4"
    )
    settings.CLIENT_IP_HEADER = ""
    assert client_ip(request) == "172.18.0.5"

    settings.CLIENT_IP_HEADER = meta_header("X-Forwarded-For")
    settings.TRUSTED_PROXY_COUNT = 1
    assert client_ip(request) == "1.2.3.4"


# secret admin path


@pytest.fixture
def secret_admin_url(settings: Settings) -> Iterator[str]:
    """Serve the admin at a secret path, then restore the URL configuration."""
    original = settings.ADMIN_URL
    settings.ADMIN_URL = "porte-secrete/"
    importlib.reload(config.urls)
    clear_url_caches()
    yield "/porte-secrete/"
    settings.ADMIN_URL = original
    importlib.reload(config.urls)
    clear_url_caches()


@pytest.mark.django_db
def test_admin_url_moves_the_admin_and_catalog_views(client: Client, secret_admin_url: str) -> None:
    """With ADMIN_URL set, the admin and the ScreenScraper views move; /admin/ is a 404."""
    assert reverse("catalog:search") == f"{secret_admin_url}screenscraper/"
    for path in ("/admin/", "/admin/login/", "/admin/screenscraper/", "/en/porte-secrete/"):
        assert client.get(path).status_code == 404

    response = client.get(secret_admin_url)
    assert response.status_code == 302
    assert response["Location"].startswith(f"{secret_admin_url}login/")

    login_verified(client, _owner())
    assert client.get(secret_admin_url).status_code == 200
    html = client.get(f"{secret_admin_url}reviews/review/").content.decode()
    assert not re.search(r'(href|action)="/admin/', html)


@pytest.mark.parametrize("value", ["/admin/", "admin", "../admin/", "a//", "en/", "jeux/"])
def test_admin_url_rejects_unsafe_paths_and_public_prefixes(value: str) -> None:
    """A leading slash, a missing slash, dots or a public prefix are refused."""
    with pytest.raises(ImproperlyConfigured):
        admin_url(value)


def _first_segments(patterns: list[URLPattern | URLResolver]) -> set[str]:
    """Return the first path segment of every route, looking through empty-prefix includes."""
    segments: set[str] = set()
    for pattern in patterns:
        first = str(pattern.pattern).lstrip("^").split("/", 1)[0]
        if first:
            segments.add(first)
        elif isinstance(pattern, URLResolver):
            segments |= _first_segments(pattern.url_patterns)
    return segments


def test_public_url_prefixes_cover_every_public_route() -> None:
    """PUBLIC_URL_PREFIXES lists every first segment of i18n_patterns, /en/, static and media."""
    public: set[str] = {code for code, _name in django_settings.LANGUAGES}
    public |= {django_settings.STATIC_URL.strip("/"), django_settings.MEDIA_URL.strip("/")}
    with translation.override(django_settings.LANGUAGE_CODE):
        for pattern in get_resolver().url_patterns:
            if isinstance(pattern, URLResolver) and isinstance(
                pattern.pattern, LocalePrefixPattern
            ):
                public |= _first_segments(pattern.url_patterns)
    public.discard(django_settings.LANGUAGE_CODE)

    assert {"jeux", "stats", "filtres", "genres", "en", "static", "media"} <= public
    assert public <= PUBLIC_URL_PREFIXES, sorted(public - PUBLIC_URL_PREFIXES)


# enrolment


def _enrol(*args: str) -> str:
    """Run setup_admin_2fa and return its output."""
    out = io.StringIO()
    call_command("setup_admin_2fa", *args, stdout=out)
    return out.getvalue()


@pytest.mark.django_db
def test_setup_command_refuses_to_replace_without_reset() -> None:
    """A second run fails and keeps the enrolled device and codes."""
    user = _owner()
    _enrol("owner")
    key = TOTPDevice.objects.get(user=user).key

    with pytest.raises(CommandError, match="--reset"):
        _enrol("owner")

    assert TOTPDevice.objects.get(user=user).key == key
    assert StaticToken.objects.filter(device__user=user).count() == services.BACKUP_CODE_COUNT


@pytest.mark.django_db
def test_provisioning_uri_suits_authenticator_apps() -> None:
    """The otpauth URI names the issuer and account, with SHA1, 6 digits and 30 s steps."""
    _owner()

    enrolment = services.enrol_admin(username="owner")

    uri = urlsplit(enrolment.config_url)
    query = parse_qs(uri.query)
    assert (uri.scheme, uri.netloc) == ("otpauth", "totp")
    assert unquote(uri.path) == "/Undervolt Review:owner"
    assert query["issuer"] == ["Undervolt Review"]
    assert query["algorithm"] == ["SHA1"]
    assert query["digits"] == ["6"]
    assert query["period"] == ["30"]
    assert query["secret"] == [enrolment.secret]


@pytest.mark.django_db
def test_enrolment_repr_hides_the_secrets() -> None:
    """repr() of an enrolment never shows the key, the URI or the backup codes."""
    _owner()

    enrolment = services.enrol_admin(username="owner")

    text = repr(enrolment)
    assert "owner" in text
    assert enrolment.secret not in text
    assert "otpauth" not in text
    assert not any(code in text for code in enrolment.backup_codes)


# settings


def _settings_with(monkeypatch: pytest.MonkeyPatch, **env: str) -> dict[str, Any]:
    """Evaluate config/settings.py with extra environment variables."""
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return runpy.run_path(str(ROOT / "config" / "settings.py"))


def test_https_hardening_outside_debug(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without DEBUG, cookies are secure and the proxy SSL header is read from the environment."""
    values = _settings_with(monkeypatch, DEBUG="0", SECURE_PROXY_SSL_HEADER="X-Forwarded-Proto")

    assert values["SESSION_COOKIE_SECURE"] is True
    assert values["CSRF_COOKIE_SECURE"] is True
    assert values["SECURE_PROXY_SSL_HEADER"] == ("HTTP_X_FORWARDED_PROTO", "https")


def test_cache_dir_defaults_to_a_private_project_folder(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without CACHE_DIR, the unpickled file cache lives in BASE_DIR/var/cache, never in /tmp."""
    monkeypatch.delenv("CACHE_DIR", raising=False)

    location = Path(_settings_with(monkeypatch)["CACHES"]["default"]["LOCATION"])

    assert location == ROOT / "var" / "cache"


@pytest.mark.parametrize(
    "url",
    [
        "postgres://undervolt:undervolt@localhost:5432/undervolt",
        "postgres://postgres:pw@localhost:5433/undervolt",
        "postgres://undervolt:pw@localhost/undervolt",
    ],
    ids=["port-5432", "other-user", "no-port-means-5432"],
)
def test_test_settings_refuse_the_real_database(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    """settings_test refuses port 5432 and any user but undervolt, so tests never hit real data."""
    monkeypatch.setenv("DATABASE_URL", os.environ["DATABASE_URL"])
    monkeypatch.setenv("TEST_DATABASE_URL", url)

    with pytest.raises(ImproperlyConfigured):
        runpy.run_path(str(ROOT / "config" / "settings_test.py"))
