"""Admin lock-down: two-factor login, secret admin path, login lockout and HTTPS settings."""

import base64
import importlib
import io
import re
import runpy
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from axes.models import AccessAttempt
from django.conf import settings as django_settings
from django.contrib import admin
from django.contrib.auth.models import User
from django.core.exceptions import ImproperlyConfigured
from django.core.management import CommandError, call_command
from django.http import HttpRequest
from django.test import Client, RequestFactory
from django.urls import URLPattern, URLResolver, clear_url_caches, get_resolver, reverse
from django.urls.resolvers import LocalePrefixPattern
from django.utils import translation
from django_otp.admin import OTPAdminSite
from django_otp.oath import totp
from django_otp.plugins.otp_static.models import StaticDevice, StaticToken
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


def _owner(username: str = "owner") -> User:
    """Create the superuser the site belongs to (password "pw")."""
    return User.objects.create_superuser(username, f"{username}@example.com", "pw")


def _code(device: TOTPDevice) -> str:
    """Return the device's current 6-digit TOTP code."""
    value = totp(device.bin_key, device.step, device.t0, device.digits, device.drift)
    return str(value).zfill(device.digits)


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
    assert admin.site.name == "admin"
    assert reverse("admin:index") == "/admin/"


@pytest.mark.django_db
def test_password_session_without_otp_is_sent_to_login(client: Client) -> None:
    """A superuser logged in by password only is treated as not staff."""
    client.force_login(_owner())

    response = client.get("/admin/")

    assert response.status_code == 302
    assert response["Location"].startswith(LOGIN_URL)


@pytest.mark.django_db
def test_verified_session_opens_the_admin(client: Client) -> None:
    """A session verified by an OTP device opens the admin."""
    login_verified(client, _owner())

    assert _is_admin(client)


@pytest.mark.django_db
def test_login_page_asks_for_the_code_in_french(client: Client) -> None:
    """The login form shows the verification code field, labelled in French."""
    html = client.get(LOGIN_URL).content.decode()

    assert 'name="otp_token"' in html
    assert "Code de vérification" in html
    assert 'autocomplete="one-time-code"' in html
    assert 'name="otp_device"' not in html


@pytest.mark.django_db
def test_correct_totp_code_logs_in(client: Client) -> None:
    """Username, password and the current TOTP code log the owner in."""
    enrolment = services.enrol_admin(username=_owner().username)
    device = TOTPDevice.objects.get(user__username=enrolment.username)

    response = _login(client, _code(device))

    assert response.status_code == 302
    assert response["Location"] == "/admin/"
    assert _is_admin(client)


LOGIN_ERROR = "Identifiant, mot de passe ou code incorrect."
SECRET_PASSWORD = "Mot-de-passe-tres-secret-42"


def _wrong_code(device: TOTPDevice) -> str:
    """Return a 6-digit code that is not the device's current one."""
    return str((int(_code(device)) + 1) % 1_000_000).zfill(6)


@pytest.mark.django_db
@pytest.mark.parametrize("case", ["wrong code", "missing code", "blank code", "backup typo"])
def test_right_password_with_a_bad_code_shows_the_generic_error(client: Client, case: str) -> None:
    """A right password with a bad or missing code is refused with the generic error only."""
    services.enrol_admin(username=_owner().username)
    device = TOTPDevice.objects.get(user__username="owner")
    token = {"wrong code": _wrong_code(device), "missing code": "", "blank code": "   "}.get(
        case, "zzzzzzzz"
    )

    response = _login(client, token)

    html = response.content.decode()
    assert response.status_code == 200
    assert LOGIN_ERROR in html
    assert "jeton" not in html.lower()
    assert "Code de vérification incorrect" not in html
    assert not _is_admin(client)


@pytest.mark.django_db
@pytest.mark.parametrize("case", ["wrong password", "unknown user", "throttled code", "no device"])
def test_every_login_failure_shows_the_same_error(client: Client, case: str) -> None:
    """Bad password, unknown user, throttled code or no device: one message, never a hint."""
    user = _owner()
    if case != "no device":
        services.enrol_admin(username=user.username)
    device = TOTPDevice.objects.filter(user=user).first()
    code = _code(device) if device else "123456"
    if case == "throttled code":
        assert device is not None
        _login(Client(), _wrong_code(device))
    username = "ghost" if case == "unknown user" else "owner"
    password = "wrong" if case == "wrong password" else "pw"

    response = _login(client, code, username=username, password=password)

    html = response.content.decode()
    assert response.status_code == 200
    assert html.count(LOGIN_ERROR) == 1
    assert "temporairement" not in html
    assert not _is_admin(client)


@pytest.mark.django_db
@pytest.mark.parametrize("token", ["000000", "", "zzzzzzzz"])
def test_password_is_never_rendered_back(client: Client, token: str) -> None:
    """After a refused code, the page does not send the typed password back."""
    user = _owner()
    user.set_password(SECRET_PASSWORD)
    user.save()
    services.enrol_admin(username="owner")

    response = _login(client, token, password=SECRET_PASSWORD)

    html = response.content.decode()
    assert response.status_code == 200
    assert LOGIN_ERROR in html
    assert SECRET_PASSWORD not in html
    assert re.search(r'<input[^>]*name="password"[^>]*value=', html) is None


@pytest.mark.django_db
def test_user_without_devices_cannot_log_in(client: Client) -> None:
    """A staff user who was never enrolled cannot log in, whatever the code."""
    _owner()

    for token in ("123456", "abcdefgh"):
        response = _login(client, token)
        assert response.status_code == 200
        assert not _is_admin(client)


@pytest.mark.django_db
def test_totp_code_works_only_once(client: Client) -> None:
    """A TOTP code cannot be replayed in a second session."""
    services.enrol_admin(username=_owner().username)
    device = TOTPDevice.objects.get(user__username="owner")
    code = _code(device)
    assert _login(client, code).status_code == 302

    other = Client()
    response = _login(other, code)

    assert response.status_code == 200
    assert not _is_admin(other)


@pytest.mark.django_db
def test_wrong_code_throttles_the_device(client: Client) -> None:
    """django-otp's throttling stays on: right after a wrong code, even the right one waits."""
    services.enrol_admin(username=_owner().username)
    device = TOTPDevice.objects.get(user__username="owner")
    wrong = str((int(_code(device)) + 1) % 1_000_000).zfill(6)
    _login(client, wrong)

    response = _login(client, _code(device))

    assert response.status_code == 200
    assert not _is_admin(client)
    device.refresh_from_db()
    assert device.throttling_failure_count == 1


@pytest.mark.django_db
def test_backup_code_works_once(client: Client) -> None:
    """A backup code logs in once, then is gone."""
    enrolment = services.enrol_admin(username=_owner().username)
    code = enrolment.backup_codes[0]

    assert _login(client, code).status_code == 302
    assert _is_admin(client)
    assert not StaticToken.objects.filter(token=code).exists()
    assert StaticToken.objects.count() == services.BACKUP_CODE_COUNT - 1

    other = Client()
    response = _login(other, code)
    assert response.status_code == 200
    assert not _is_admin(other)


@pytest.mark.django_db
def test_backup_code_ignores_case_and_spaces(client: Client) -> None:
    """A backup code typed in capitals or with spaces still matches."""
    enrolment = services.enrol_admin(username=_owner().username)
    code = enrolment.backup_codes[1]

    assert _login(client, f" {code[:4].upper()} {code[4:]} ").status_code == 302
    assert _is_admin(client)


@pytest.mark.django_db
def test_code_of_another_user_is_refused(client: Client) -> None:
    """A user's backup code never logs in another account."""
    services.enrol_admin(username=_owner().username)
    other = services.enrol_admin(username=_owner("other").username)

    response = _login(client, other.backup_codes[0])

    assert response.status_code == 200
    assert not _is_admin(client)
    assert StaticToken.objects.filter(token=other.backup_codes[0]).exists()


# ScreenScraper admin views


@pytest.mark.django_db
def test_screenscraper_views_require_a_second_factor(client: Client) -> None:
    """The catalog admin views refuse a password-only superuser session."""
    client.force_login(_owner())

    for url in (SEARCH_URL, "/admin/screenscraper/vignette/3/1/"):
        response = client.get(url)
        assert response.status_code == 302
        assert response["Location"].startswith(LOGIN_URL)
    for url in ("/admin/screenscraper/importer/", "/admin/screenscraper/actualiser/1/"):
        response = client.post(url, {"screenscraper_id": 3, "system_id": 1})
        assert response.status_code == 302
        assert response["Location"].startswith(LOGIN_URL)


@pytest.mark.django_db
def test_screenscraper_views_open_with_a_second_factor(client: Client, settings: Settings) -> None:
    """A verified session reaches the catalog admin views."""
    settings.SCREENSCRAPER_DEVID = ""
    login_verified(client, _owner())

    assert client.get(SEARCH_URL).status_code == 200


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
    assert reverse("admin:index") == secret_admin_url
    assert reverse("admin:login") == f"{secret_admin_url}login/"
    assert reverse("catalog:search") == f"{secret_admin_url}screenscraper/"
    for path in ("/admin/", "/admin/login/", "/admin/screenscraper/", "/en/porte-secrete/"):
        assert client.get(path).status_code == 404

    response = client.get(secret_admin_url)
    assert response.status_code == 302
    assert response["Location"].startswith(f"{secret_admin_url}login/")

    login_verified(client, _owner())
    assert client.get(secret_admin_url).status_code == 200
    assert client.get(f"{secret_admin_url}screenscraper/").status_code == 200
    html = client.get(f"{secret_admin_url}reviews/review/").content.decode()
    assert f'href="{secret_admin_url}screenscraper/"' in html
    assert not re.search(r'(href|action)="/admin/', html)


@pytest.mark.parametrize("value", ["admin/", "porte-secrete/", "a/b_c/", "K3x9-gestion/"])
def test_admin_url_accepts_relative_slash_terminated_paths(value: str) -> None:
    """A path of letters, digits, - and _ segments, ending with a slash, is accepted."""
    assert admin_url(value) == value


@pytest.mark.parametrize(
    "value",
    ["", "/admin/", "admin", "../admin/", "a/../b/", "a/./", "a//", "a.b/", "<int:x>/", "a b/"],
)
def test_admin_url_rejects_unsafe_paths(value: str) -> None:
    """A leading slash, a missing trailing slash, dots or odd characters are refused."""
    with pytest.raises(ImproperlyConfigured):
        admin_url(value)


@pytest.mark.parametrize(
    "value", ["en/", "en/admin/", "static/", "media/x/", "jeux/", "stats/", "filtres/", "genres/"]
)
def test_admin_url_rejects_public_prefixes(value: str) -> None:
    """An admin path starting like a public route would hide it, so it is refused."""
    with pytest.raises(ImproperlyConfigured, match="public prefix"):
        admin_url(value)


def _first_segments(patterns: list[URLPattern | URLResolver]) -> set[str]:
    """Return the first path segment of every route, looking through empty-prefix includes."""
    segments: set[str] = set()
    for pattern in patterns:
        route = str(pattern.pattern)
        first = route.lstrip("^").split("/", 1)[0]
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


# lockout


def _fail(client: Client, times: int, *, username: str = "owner", ip: str = "10.0.0.1") -> None:
    """Post a wrong password the given number of times."""
    for _ in range(times):
        _login(client, "000000", username=username, password="wrong", REMOTE_ADDR=ip)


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


@pytest.mark.django_db
def test_lockout_needs_the_full_limit(client: Client) -> None:
    """One failure short of the limit, the right credentials still log in."""
    services.enrol_admin(username=_owner().username)
    device = TOTPDevice.objects.get(user__username="owner")
    _fail(client, django_settings.AXES_FAILURE_LIMIT - 1)

    assert _login(client, _code(device), REMOTE_ADDR="10.0.0.1").status_code == 302


@pytest.mark.django_db
def test_lockout_is_per_username_and_ip(client: Client) -> None:
    """A lockout neither blocks the same user from another IP nor another user from that IP."""
    owner = services.enrol_admin(username=_owner().username)
    other = services.enrol_admin(username=_owner("other").username)
    _fail(client, django_settings.AXES_FAILURE_LIMIT, username="owner", ip="10.0.0.1")

    other_ip = _login(Client(), owner.backup_codes[0], REMOTE_ADDR="10.0.0.2")
    other_user = _login(Client(), other.backup_codes[0], username="other", REMOTE_ADDR="10.0.0.1")

    assert other_ip.status_code == 302
    assert other_user.status_code == 302


@pytest.mark.django_db
def test_axes_reset_unlocks(client: Client) -> None:
    """manage.py axes_reset lifts the lockout."""
    enrolment = services.enrol_admin(username=_owner().username)
    _fail(client, django_settings.AXES_FAILURE_LIMIT)
    assert AccessAttempt.objects.exists()

    call_command("axes_reset", stdout=io.StringIO())

    response = _login(client, enrolment.backup_codes[0], REMOTE_ADDR="10.0.0.1")
    assert response.status_code == 302


@pytest.mark.django_db
def test_wrong_codes_do_not_count_as_password_failures(client: Client) -> None:
    """Wrong codes after the right password are throttled by django-otp, not locked by axes."""
    services.enrol_admin(username=_owner().username)
    for _ in range(django_settings.AXES_FAILURE_LIMIT):
        _login(client, "abcdefgh", REMOTE_ADDR="10.0.0.1")

    assert not AccessAttempt.objects.exists()


# client IP


def _request(**meta: str) -> HttpRequest:
    """Build a GET request with the given META entries."""
    return RequestFactory().get("/", **meta)  # type: ignore[arg-type]


def test_client_ip_ignores_proxy_headers_by_default(settings: Settings) -> None:
    """Without a configured header, a forged X-Forwarded-For is ignored."""
    settings.CLIENT_IP_HEADER = ""

    request = _request(REMOTE_ADDR="203.0.113.9", HTTP_X_FORWARDED_FOR="1.2.3.4")

    assert client_ip(request) == "203.0.113.9"


@pytest.mark.parametrize(
    ("forwarded", "count", "expected"),
    [
        ("1.2.3.4", 1, "1.2.3.4"),
        ("6.6.6.6, 1.2.3.4", 1, "1.2.3.4"),
        ("6.6.6.6, 1.2.3.4, 10.0.0.2", 2, "1.2.3.4"),
        ("", 1, "172.18.0.5"),
        ("not-an-ip", 1, "172.18.0.5"),
    ],
)
def test_client_ip_reads_the_trusted_proxy_entry(
    settings: Settings, forwarded: str, count: int, expected: str
) -> None:
    """With a configured header, the entry TRUSTED_PROXY_COUNT from the right is the client."""
    settings.CLIENT_IP_HEADER = meta_header("X-Forwarded-For")
    settings.TRUSTED_PROXY_COUNT = count

    request = _request(REMOTE_ADDR="172.18.0.5", HTTP_X_FORWARDED_FOR=forwarded)

    assert client_ip(request) == expected


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("", ""),
        ("X-Real-IP", "HTTP_X_REAL_IP"),
        ("x-forwarded-for", "HTTP_X_FORWARDED_FOR"),
        ("HTTP_X_FORWARDED_PROTO", "HTTP_X_FORWARDED_PROTO"),
    ],
)
def test_meta_header_names(name: str, key: str) -> None:
    """Header names from the environment become request.META keys."""
    assert meta_header(name) == key


# management command


def _enrol(*args: str) -> str:
    """Run setup_admin_2fa and return its output."""
    out = io.StringIO()
    call_command("setup_admin_2fa", *args, stdout=out)
    return out.getvalue()


@pytest.mark.django_db
def test_setup_command_enrols_and_prints_once() -> None:
    """The command creates a confirmed TOTP device and backup codes, and prints them."""
    user = _owner()

    output = _enrol("owner")

    device = TOTPDevice.objects.get(user=user)
    assert device.confirmed
    assert "otpauth://totp/Undervolt%20Review%3Aowner?" in output
    assert "issuer=Undervolt%20Review" in output
    assert "█" in output or "▀" in output or "▄" in output
    codes = list(StaticToken.objects.filter(device__user=user).values_list("token", flat=True))
    assert len(codes) == services.BACKUP_CODE_COUNT
    assert all(f"  {code}\n" in output for code in codes)
    assert StaticDevice.objects.get(user=user).confirmed


@pytest.mark.django_db
def test_provisioning_uri_suits_microsoft_authenticator() -> None:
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
    device = TOTPDevice.objects.get(user__username="owner")
    assert (device.digits, device.step, device.tolerance) == (6, 30, 1)


@pytest.mark.django_db
def test_setup_command_prints_the_secret_in_groups_of_four() -> None:
    """The base32 secret is printed in groups of 4 characters for manual entry."""
    _owner()

    output = _enrol("owner")

    secret = base64.b32encode(TOTPDevice.objects.get(user__username="owner").bin_key).decode()
    grouped = re.search(r"30 s\): ((?:[A-Z2-7]{1,4} ?)+)\n", output)
    assert grouped is not None
    groups = grouped.group(1).split(" ")
    assert "".join(groups) == secret
    assert all(len(group) == 4 for group in groups[:-1])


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
def test_setup_command_reset_replaces_everything(client: Client) -> None:
    """--reset replaces the key and the backup codes; old codes and sessions stop working."""
    user = _owner()
    first = services.enrol_admin(username="owner")
    assert _login(client, first.backup_codes[0]).status_code == 302

    output = _enrol("owner", "--reset", "--light-terminal")

    assert first.grouped_secret not in output
    assert TOTPDevice.objects.filter(user=user).count() == 1
    assert not StaticToken.objects.filter(token__in=first.backup_codes).exists()
    assert StaticToken.objects.filter(device__user=user).count() == services.BACKUP_CODE_COUNT
    assert not _is_admin(client)


@pytest.mark.django_db
@pytest.mark.parametrize("staff", [None, False])
def test_setup_command_needs_an_existing_staff_user(staff: bool | None) -> None:
    """An unknown or non-staff username is refused."""
    if staff is not None:
        User.objects.create_user("owner", password="pw", is_staff=staff)

    with pytest.raises(CommandError):
        _enrol("owner")

    assert not TOTPDevice.objects.exists()


# settings


def _settings_with(monkeypatch: pytest.MonkeyPatch, **env: str) -> dict[str, object]:
    """Evaluate config/settings.py with extra environment variables."""
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return runpy.run_path(str(ROOT / "config" / "settings.py"))


def test_https_hardening_outside_debug(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without DEBUG, cookies are secure and HSTS is on; the proxy SSL header is optional."""
    values = _settings_with(
        monkeypatch, DEBUG="0", SECURE_PROXY_SSL_HEADER="X-Forwarded-Proto", ADMIN_URL=""
    )

    assert values["SESSION_COOKIE_SECURE"] is True
    assert values["CSRF_COOKIE_SECURE"] is True
    assert values["SECURE_HSTS_SECONDS"] == 0
    assert values["SECURE_HSTS_INCLUDE_SUBDOMAINS"] is False
    assert values["SECURE_PROXY_SSL_HEADER"] == ("HTTP_X_FORWARDED_PROTO", "https")
    assert values["ADMIN_URL"] == "admin/"
    assert (
        _settings_with(monkeypatch, DEBUG="0", SECURE_HSTS_SECONDS="300")["SECURE_HSTS_SECONDS"]
        == 300
    )


def test_debug_over_plain_http_is_untouched(monkeypatch: pytest.MonkeyPatch) -> None:
    """With DEBUG, no secure-only cookie, HSTS or redirect is set."""
    values = _settings_with(monkeypatch, DEBUG="1")

    for name in ("SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE", "SECURE_HSTS_SECONDS"):
        assert name not in values
    assert "SECURE_SSL_REDIRECT" not in values


def test_settings_read_the_admin_env_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """ADMIN_URL, the lockout policy and the proxy header come from the environment."""
    values = _settings_with(
        monkeypatch,
        ADMIN_URL="porte/",
        ADMIN_LOGIN_FAILURE_LIMIT="3",
        ADMIN_LOCKOUT_MINUTES="30",
        CLIENT_IP_HEADER="X-Real-IP",
        TRUSTED_PROXY_COUNT="2",
    )

    assert values["ADMIN_URL"] == "porte/"
    assert values["AXES_FAILURE_LIMIT"] == 3
    assert str(values["AXES_COOLOFF_TIME"]) == "0:30:00"
    assert values["AXES_LOCKOUT_PARAMETERS"] == [["username", "ip_address"]]
    assert values["CLIENT_IP_HEADER"] == "HTTP_X_REAL_IP"
    assert values["TRUSTED_PROXY_COUNT"] == 2


@pytest.mark.parametrize(
    ("name", "value"),
    [("ADMIN_URL", "/admin/"), ("ADMIN_URL", "../x/"), ("ADMIN_LOGIN_FAILURE_LIMIT", "0")],
)
def test_bad_admin_settings_fail_at_startup(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    """An invalid admin setting stops the start-up instead of weakening the admin."""
    with pytest.raises(ImproperlyConfigured):
        _settings_with(monkeypatch, **{name: value})


def test_default_lockout_policy() -> None:
    """The default policy is 5 failures, 15 minutes, per username and IP, behind no proxy."""
    assert django_settings.AXES_FAILURE_LIMIT == 5
    assert django_settings.AXES_COOLOFF_TIME.total_seconds() == 15 * 60
    assert django_settings.AXES_LOCKOUT_PARAMETERS == [["username", "ip_address"]]
    assert django_settings.CLIENT_IP_HEADER == ""
    assert django_settings.AXES_CLIENT_IP_CALLABLE == "modules.accounts.client_ip.client_ip"


def test_env_example_lists_the_admin_security_keys() -> None:
    """.env.example documents every new key."""
    text = (ROOT / ".env.example").read_text()
    keys = set(re.findall(r"^([A-Z_]+)=", text, flags=re.MULTILINE))

    assert {
        "ADMIN_URL",
        "ADMIN_LOGIN_FAILURE_LIMIT",
        "ADMIN_LOCKOUT_MINUTES",
        "CLIENT_IP_HEADER",
        "TRUSTED_PROXY_COUNT",
        "SECURE_COOKIES",
        "SECURE_HSTS_SECONDS",
        "SECURE_HSTS_INCLUDE_SUBDOMAINS",
        "SECURE_HSTS_PRELOAD",
        "SECURE_SSL_REDIRECT",
        "SECURE_PROXY_SSL_HEADER",
    } <= keys
