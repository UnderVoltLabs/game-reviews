"""Security: CSRF on catalog actions, download caps and checks, safe settings, no SQL injection."""

import io
import re
import runpy
from collections.abc import Iterator
from datetime import date
from html import escape
from pathlib import Path
from typing import Any, NoReturn
from urllib.parse import quote

import httpx
import pytest
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.test import Client
from django.urls import reverse
from django.utils import translation
from PIL import Image
from pytest_django import Settings

from modules.catalog import client as client_module
from modules.catalog import services as catalog_services
from modules.catalog.client import IMAGE_MAX_BYTES, PDF_MAX_BYTES, VIDEO_MAX_BYTES
from modules.games import services as games_services
from modules.games.services import GameMetadata, MediaFile
from modules.reviews import services as reviews_services
from modules.tags import services as tags_services
from tests.test_catalog import (
    DEV_ID,
    DEV_PASSWORD,
    SEARCH_URL,
    WORK_DIR,
    FakeApi,
    _assert_nothing_imported,
    _client_for,
    _stored,
    _superuser,
)
from tests.test_i18n import MEDIA_SPEC, PUBLIC_PAGES

ROOT = Path(__file__).resolve().parent.parent
MEDIA_URL = "https://api.screenscraper.fr/api2/mediaJeu.php?media=wheel"
SIZE_CAPS = {"wheel": IMAGE_MAX_BYTES, "video": VIDEO_MAX_BYTES, "manual": PDF_MAX_BYTES}
PAYLOADS = [
    "' OR 1=1 --",
    "1; DROP TABLE reviews_review; --",
    '" UNION SELECT password FROM auth_user --',
    "%' --",
    "\x00",
    ("' OR 1=1 -- " * 900)[:10_000],
]
PAYLOAD_IDS = ["or-true", "drop-table", "union", "like-wildcard", "nul-byte", "10k-chars"]
RAW_SQL = re.compile(r"\.raw\(|\.extra\(|\bRawSQL\b|\bcursor\(|\bconnection\.execute\b")


@pytest.fixture(autouse=True)
def isolated(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Fake ScreenScraper keys; lock, media, downloads and cache kept in tmp_path; French after."""
    cache.clear()
    monkeypatch.setattr(client_module, "_lock_directory", lambda: tmp_path / "locks")
    settings.MEDIA_ROOT = tmp_path / "media"
    WORK_DIR["path"] = tmp_path / "work"
    WORK_DIR["path"].mkdir()
    settings.SCREENSCRAPER_DEVID = DEV_ID
    settings.SCREENSCRAPER_DEVPASSWORD = DEV_PASSWORD
    settings.SCREENSCRAPER_SOFTNAME = "undervolt-test"
    yield
    cache.clear()
    translation.deactivate()


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> FakeApi:
    """Replace the ScreenScraper client of the catalog views and services with the fake one."""
    fake = FakeApi()
    monkeypatch.setattr(catalog_services, "ScreenScraperClient", fake.client)
    return fake


@pytest.fixture
def seeded(tmp_path: Path) -> int:
    """Create Sonic with every media (as in test_i18n), a genre and a review; return its id."""
    media = []
    for kind, content, extension in MEDIA_SPEC:
        (tmp_path / f"{kind}.src").write_bytes(content)
        media.append(MediaFile(kind=kind, path=tmp_path / f"{kind}.src", extension=extension))
    metadata = GameMetadata(3, 1, "Sonic", "Megadrive", date(1991, 6, 23), "Sega", "", "", "", 7.5)
    game_id = games_services.save_game_metadata(metadata=metadata, media=media).game_id
    tags_services.set_game_genres(
        game_id=game_id, names=["Plateforme"], english_names={"Plateforme": "Platform"}
    )
    reviews_services.create_review(game_id=game_id, scores={"jouabilite": 7, "graphismes": 9})
    return game_id


# CSRF on catalog actions
@pytest.mark.django_db
@pytest.mark.parametrize(
    ("method", "name", "args", "status"),
    [
        ("post", "catalog:import_game", [], 403),
        ("post", "catalog:refresh", [1], 403),
        ("get", "catalog:refresh", [1], 405),
    ],
)
def test_catalog_actions_refuse_tokenless_posts_and_get(
    api: FakeApi, method: str, name: str, args: list[int], status: int
) -> None:
    """A verified superuser's POST without CSRF token is a 403, a GET on refresh a 405; no call."""
    client = Client(enforce_csrf_checks=True)
    _superuser(client)

    response = getattr(client, method)(reverse(name, args=args), {"screenscraper_id": 3})

    assert response.status_code == status
    assert api.requests == []
    assert games_services.list_games().count() == 0


# download size caps
def _refused(kind: str, response: httpx.Response) -> str:
    """Download one media answered by `response`; check it is refused, no file left; the reason."""
    client, _ = _client_for(lambda request: response)
    with pytest.raises(client_module.MediaDownloadError) as raised:
        client.download_media(MEDIA_URL, kind=kind)
    assert list(WORK_DIR["path"].iterdir()) == []
    return raised.value.reason


@pytest.mark.parametrize("kind", SIZE_CAPS)
@pytest.mark.parametrize("declared", ["none", "over-cap", "understated"])
def test_download_refuses_a_media_over_its_size_cap(kind: str, declared: str) -> None:
    """Over its kind's cap, a media is refused whatever Content-Length says; no file is left."""
    limit = SIZE_CAPS[kind]
    length = {"none": None, "over-cap": limit + 1, "understated": 100}[declared]
    headers = {} if length is None else {"content-length": str(length)}
    body = httpx.ByteStream(b"x" if declared == "over-cap" else b"\x00" * (limit + 1))

    assert _refused(kind, httpx.Response(200, headers=headers, stream=body)) == "trop volumineux"


@pytest.mark.django_db
def test_byte_budget_cancels_the_import(api: FakeApi, monkeypatch: pytest.MonkeyPatch) -> None:
    """Once the import's byte budget is spent, the import is cancelled and nothing is saved."""
    monkeypatch.setattr(catalog_services, "ByteBudget", lambda: client_module.ByteBudget(total=100))
    before = _stored()

    with pytest.raises(client_module.IncompleteImportError) as raised:
        catalog_services.import_game(screenscraper_id=3, system_id=1, client=api.client())

    assert "volume total dépassé" in raised.value.message
    _assert_nothing_imported(before)


# download content checks
@pytest.mark.parametrize(
    ("kind", "body", "reason"),
    [
        ("wheel", b"<!DOCTYPE html><html><script>alert(1)</script></html>", "image invalide"),
        ("fanart", b'<svg xmlns="http://www.w3.org/2000/svg"><script/></svg>', "image invalide"),
        ("video", b"<html><body>not a video</body></html>", "contenu invalide"),
        ("video", b"\x00\x00\x00\x18moovmp42" + b"\x00" * 32, "contenu invalide"),
        ("manual", b"<html>%PDF-1.4</html>", "contenu invalide"),
        ("manual", b"PK\x03\x04not-a-pdf", "contenu invalide"),
    ],
    ids=["html-image", "svg-image", "html-video", "bad-mp4", "html-pdf", "zip-pdf"],
)
def test_download_refuses_fake_content(kind: str, body: bytes, reason: str) -> None:
    """HTML or SVG served as an image, or a wrong MP4/PDF signature, is refused; no file left."""
    response = httpx.Response(200, headers={"content-type": "image/png"}, content=body)

    assert _refused(kind, response) == reason


@pytest.mark.filterwarnings("ignore::PIL.Image.DecompressionBombWarning")
def test_download_refuses_a_decompression_bomb() -> None:
    """A blank PNG, small on disk but over Image.MAX_IMAGE_PIXELS, is refused; no file left."""
    buffer = io.BytesIO()
    Image.new("1", (10_000, 9_000)).save(buffer, format="PNG")
    bomb = buffer.getvalue()
    assert 10_000 * 9_000 > (Image.MAX_IMAGE_PIXELS or 0)
    assert len(bomb) < IMAGE_MAX_BYTES // 100

    assert _refused("fanart", httpx.Response(200, content=bomb)) == "dimensions excessives"


# production settings defaults
def _run_settings(monkeypatch: pytest.MonkeyPatch, **env: str | None) -> dict[str, Any]:
    """Evaluate config/settings.py without DEBUG and ALLOWED_HOSTS, plus the given variables."""
    for name, value in {"DEBUG": None, "ALLOWED_HOSTS": None, **env}.items():
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    return runpy.run_path(str(ROOT / "config" / "settings.py"))


def test_settings_default_to_debug_off_and_local_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without DEBUG or ALLOWED_HOSTS, debug is off and only local hosts are allowed (never *)."""
    values = _run_settings(monkeypatch)

    assert values["DEBUG"] is False
    assert "*" not in values["ALLOWED_HOSTS"]
    assert values["ALLOWED_HOSTS"] == ["localhost", "127.0.0.1"]


@pytest.mark.parametrize("name", ["SECRET_KEY", "DATABASE_URL"])
@pytest.mark.parametrize("value", [None, ""], ids=["unset", "empty"])
def test_settings_require_secret_key_and_database_url(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str | None
) -> None:
    """A missing or empty SECRET_KEY or DATABASE_URL stops the settings from loading."""
    with pytest.raises(ImproperlyConfigured, match=name):
        _run_settings(monkeypatch, **{name: value})


# no external call from public pages
@pytest.mark.django_db
@pytest.mark.parametrize("path", [path for pair in PUBLIC_PAGES for path in pair])
def test_public_pages_make_no_external_call(
    client: Client, seeded: int, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """Every public page renders in both languages while any httpx or ScreenScraper use fails."""
    calls: list[str] = []

    def refuse(*args: object, **kwargs: object) -> NoReturn:
        """Record the attempted call, then fail it."""
        calls.append(repr(args[:2]))
        raise AssertionError("a public page tried an external call")

    monkeypatch.setattr(httpx.Client, "send", refuse)
    monkeypatch.setattr(httpx.AsyncClient, "send", refuse)
    monkeypatch.setattr(client_module.ScreenScraperClient, "__init__", refuse)

    response = client.get(path.format(id=seeded))

    assert response.status_code == 200, path
    assert calls == []


# SQL injection
def _counts() -> tuple[int, int, int]:
    """Return the review, game and user counts."""
    games = games_services.list_games().count()
    return reviews_services.count_reviews(), games, User.objects.count()


def _assert_handled(response: Any, payload: str, where: str) -> None:
    """Fail on a 500 or another unexpected status, or when the payload is echoed unescaped."""
    assert response.status_code in {200, 302, 400, 404}, (where, response.status_code)
    if escape(payload) != payload:
        assert payload not in response.content.decode(errors="replace"), where


@pytest.mark.django_db
@pytest.mark.parametrize("payload", PAYLOADS, ids=PAYLOAD_IDS)
def test_hostile_public_input_is_plain_data(client: Client, seeded: int, payload: str) -> None:
    """Filters (page and HTMX fragment), genre slug, game id and stats query never break."""
    before = _counts()
    fields = ("plateforme", "note_min", "note_max", "tri")
    every_field = dict.fromkeys(fields, payload)
    in_path = quote(payload, safe="")
    htmx = {"HX-Request": "true"}
    requests: list[tuple[str, dict[str, str], dict[str, str]]] = [
        *(("/filtres/", {field: payload}, {}) for field in fields),
        ("/filtres/", every_field, htmx),
        ("/en/filters/", every_field, htmx),
        ("/filtres/formulaire/", every_field, htmx),
        (f"/genres/{in_path}/", {}, {}),
        (f"/jeux/{in_path}/", {}, {}),
        (f"/en/games/{in_path}/", {}, {}),
        ("/stats/", every_field, {}),
        ("/stats/resume/", every_field, htmx),
    ]

    for path, data, headers in requests:
        _assert_handled(client.get(path, data, headers=headers), payload, path)

    assert _counts() == before


@pytest.mark.django_db
def test_unknown_sort_falls_back_to_the_default_order(seeded: int) -> None:
    """A hostile sort key never reaches ORDER BY: the reviews keep the default (recent) order."""
    older = games_services.create_game(title="Older", platform="Megadrive").pk
    reviews_services.create_review(
        game_id=older, scores={"jouabilite": 10}, published_on=date(2000, 1, 1)
    )

    def order(sort: str) -> list[int]:
        """Return the game ids of the filtered cards for the given sort key."""
        cards = reviews_services.filtered_review_cards(
            platform=None, min_score=None, max_score=None, sort=sort, limit=10
        )
        return [card.game_id for card in cards]

    assert order("score_desc") == [older, seeded]
    for payload in PAYLOADS:
        assert order(payload) == order("recent") == [seeded, older]


@pytest.mark.django_db
@pytest.mark.parametrize("payload", PAYLOADS, ids=PAYLOAD_IDS)
def test_hostile_admin_login_username_is_plain_data(client: Client, payload: str) -> None:
    """A hostile username is refused like any wrong login: no 500, no echo, nothing created."""
    User.objects.create_superuser("owner", "owner@example.com", "pw")
    before = _counts()
    data = {"username": payload, "password": "pw", "otp_token": "123456", "next": "/admin/"}

    response = client.post("/admin/login/", data)

    _assert_handled(response, payload, "admin login")
    assert response.status_code == 200
    assert client.get("/admin/").status_code == 302
    assert _counts() == before


@pytest.mark.django_db
@pytest.mark.parametrize("payload", PAYLOADS, ids=PAYLOAD_IDS)
def test_hostile_search_term_is_plain_data(client: Client, api: FakeApi, payload: str) -> None:
    """A hostile ScreenScraper search term reaches the mocked API verbatim, or is refused."""
    _superuser(client)
    before = _counts()

    response = client.get(SEARCH_URL, {"nom": payload, "systeme": "1"})

    _assert_handled(response, payload, "screenscraper search")
    assert response.status_code == 200
    term = payload.strip()
    valid = 2 <= len(term) <= 100 and "\x00" not in term
    sent = [r.url.params["recherche"] for r in api.requests if "jeuRecherche" in r.url.path]
    assert sent == ([term] if valid else [])
    assert _counts() == before


def test_app_code_uses_no_raw_sql() -> None:
    """modules/ and config/ (migrations aside) call no raw-SQL API: the ORM only."""
    samples = ("x.objects.raw(q)", "qs.extra(where=w)", "RawSQL(q, [])", "c.cursor()")
    assert all(RAW_SQL.search(sample) for sample in (*samples, "connection.execute(q)"))

    scanned = [
        path
        for folder in ("modules", "config")
        for path in sorted((ROOT / folder).rglob("*.py"))
        if "migrations" not in path.parts
    ]
    assert ROOT / "modules" / "reviews" / "services.py" in scanned
    found = [
        f"{path.relative_to(ROOT)}:{number}"
        for path in scanned
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if RAW_SQL.search(line)
    ]

    assert found == []
