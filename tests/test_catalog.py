import copy
import fcntl
import hashlib
import importlib.util
import io
import itertools
import json
import logging
import os
import re
import stat
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager
from datetime import date
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from urllib.parse import unquote

import httpx
import pytest
from django.contrib.auth.models import Permission, User
from django.contrib.messages import get_messages
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.files.storage import default_storage
from django.test import Client
from django.utils import translation
from PIL import Image
from pytest_django import DjangoAssertNumQueries, DjangoCaptureOnCommitCallbacks, Settings

from modules.catalog import client as client_module
from modules.catalog import parsing
from modules.catalog import services as catalog_services
from modules.catalog.client import (
    ApiClosedError,
    BadCredentialsError,
    BadRequestError,
    ByteBudget,
    GameNotFoundOnScreenScraperError,
    IncompleteImportError,
    MediaDownloadError,
    NotConfiguredError,
    QuotaExceededError,
    RateLimitedError,
    ScreenScraperClient,
    ScreenScraperError,
    SoftwareBlacklistedError,
    TooManyUnknownError,
    UnavailableError,
)
from modules.games import services as games_services
from modules.games.services import MediaFile
from modules.tags import services as tags_services
from tests.admin_login import login_verified

ROOT = Path(__file__).resolve().parent.parent
SAMPLE: dict[str, Any] = json.loads(
    (ROOT / "modules/catalog/samples/jeuInfos_sample.json").read_text(encoding="utf-8")
)
SETTINGS_PATH = ROOT / "config" / "settings.py"
SETTINGS_TEST_PATH = ROOT / "config" / "settings_test.py"

DEV_ID = "dev-id-x"
DEV_PASSWORD = "dev-secret-pw"
USER_ID = "user-id-x"
USER_PASSWORD = "user-secret-pw"
SECRETS = (DEV_PASSWORD, USER_PASSWORD)
XSS = "<script>alert(1)</script>"
ESCAPED_XSS = "&lt;script&gt;alert(1)&lt;/script&gt;"
FAKE_MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32
FAKE_PDF = b"%PDF-1.4\n%%EOF\n"
SEARCH_URL = "/admin/screenscraper/"
IMPORT_URL = "/admin/screenscraper/importer/"
SECRET_MEDIA_URL = (
    "https://api.screenscraper.fr/api2/mediaJeu.php"
    f"?devid={DEV_ID}&devpassword={DEV_PASSWORD}&jeuid=3&media=box-2D(eu)"
)

SEARCH_PAYLOAD: dict[str, Any] = {
    "response": {
        "jeux": [
            {
                "id": "3",
                "noms": [{"region": "eu", "text": "Sonic the Hedgehog"}],
                "systeme": {"id": "1", "text": "Megadrive"},
                "dates": [{"region": "eu", "text": "1991-06-23"}],
                "medias": [
                    {"type": "box-2D", "region": "eu", "format": "png", "url": SECRET_MEDIA_URL}
                ],
            }
        ]
    }
}
SYSTEMS_PAYLOAD: dict[str, Any] = {
    "response": {
        "systemes": [
            {"id": "1", "noms": {"nom_eu": "Megadrive"}},
            {"id": "2", "noms": {"nom_eu": "Master System"}},
        ]
    }
}


def _image(fmt: str = "PNG", size: tuple[int, int] = (8, 8), mode: str = "RGB") -> bytes:
    """Return the bytes of a small generated image."""
    color = (255, 0, 0, 128) if mode == "RGBA" else (255, 0, 0)
    buffer = io.BytesIO()
    Image.new(mode, size, color).save(buffer, format=fmt)
    return buffer.getvalue()


WORK_DIR: dict[str, Path] = {}


class _Client(ScreenScraperClient):
    """The real client, with a default download directory for tests that do not care."""

    def download_media(
        self,
        url: str,
        *,
        kind: str,
        directory: Path | None = None,
        budget: ByteBudget | None = None,
    ) -> MediaFile:
        """Download into the test work directory unless another one is given."""
        return super().download_media(
            url, kind=kind, directory=directory or WORK_DIR["path"], budget=budget
        )


def _leftovers() -> list[str]:
    """Return the names of the files left in the work directory."""
    return sorted(path.name for path in WORK_DIR["path"].iterdir())


class FakeApi:
    """A fake ScreenScraper server for httpx.MockTransport; records every request."""

    def __init__(self) -> None:
        """Start with the sample game, one search result and a small PNG for every image."""
        self.requests: list[httpx.Request] = []
        self.sleeps: list[float] = []
        self.status: int | None = None
        self.game: Any = copy.deepcopy(SAMPLE)
        self.search: Any = copy.deepcopy(SEARCH_PAYLOAD)
        self.image: bytes = _image()
        self.max_per_min = 1000
        self.failing: set[str] = set()
        self.junk: set[str] = set()

    def count(self, endpoint: str) -> int:
        """Return how many requests hit the given endpoint file (e.g. jeuInfos.php)."""
        return sum(1 for request in self.requests if request.url.path.endswith(f"/{endpoint}"))

    def last(self, endpoint: str) -> httpx.Request:
        """Return the latest request made to the given endpoint file."""
        return [r for r in self.requests if r.url.path.endswith(f"/{endpoint}")][-1]

    def client(self) -> _Client:
        """Return a client wired to this fake server, with a recording sleep."""
        return _Client(transport=httpx.MockTransport(self), sleep=self.sleeps.append)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Answer one request."""
        self.requests.append(request)
        path, url = request.url.path, str(request.url)
        if path.endswith("/ssuserInfos.php"):
            payload = {"response": {"ssuser": {"maxrequestspermin": str(self.max_per_min)}}}
            return httpx.Response(200, json=payload)
        if any(part in url for part in self.failing):
            return httpx.Response(500)
        if any(part in url for part in self.junk):
            return httpx.Response(200, content=b"junk")
        json_endpoints = {
            "/api2/systemesListe.php": SYSTEMS_PAYLOAD,
            "/api2/jeuRecherche.php": self.search,
            "/api2/jeuInfos.php": self.game,
        }
        if path in json_endpoints:
            if self.status is not None:
                return httpx.Response(self.status)
            return httpx.Response(200, json=json_endpoints[path])
        if path == "/api2/mediaJeu.php":
            return httpx.Response(200, content=self.image)
        if path == "/api2/mediaVideoJeu.php":
            return httpx.Response(200, content=FAKE_MP4)
        if path == "/api2/mediaManuelJeu.php":
            return httpx.Response(200, content=FAKE_PDF)
        return httpx.Response(404)


def _client_for(
    handler: Callable[[httpx.Request], httpx.Response],
) -> tuple[_Client, list[httpx.Request]]:
    """Return a client on a custom handler and the list of requests it received."""
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        """Record the request, then answer it."""
        seen.append(request)
        return handler(request)

    transport = httpx.MockTransport(wrapped)
    return _Client(transport=transport, sleep=lambda _: None), seen


REAL_LOCK_DIRECTORY = client_module._lock_directory


@pytest.fixture(autouse=True)
def configured(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    """Fill in the SCREENSCRAPER_* settings, use a temporary MEDIA_ROOT, lock folder and cache."""
    cache.clear()
    monkeypatch.setattr(client_module, "_lock_directory", lambda: tmp_path / "locks")
    settings.MEDIA_ROOT = tmp_path / "media"
    WORK_DIR["path"] = tmp_path / "work"
    WORK_DIR["path"].mkdir()
    settings.SCREENSCRAPER_DEVID = DEV_ID
    settings.SCREENSCRAPER_DEVPASSWORD = DEV_PASSWORD
    settings.SCREENSCRAPER_SOFTNAME = "undervolt-test"
    settings.SCREENSCRAPER_SSID = USER_ID
    settings.SCREENSCRAPER_SSPASSWORD = USER_PASSWORD
    yield
    cache.clear()


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> FakeApi:
    """Replace the real ScreenScraper client of the views and services with the fake one."""
    fake = FakeApi()
    monkeypatch.setattr(catalog_services, "ScreenScraperClient", fake.client)
    return fake


def _superuser(client: Client) -> User:
    """Log a superuser in."""
    user = User.objects.create_superuser("admin", "admin@example.com", "pw")
    login_verified(client, user)
    return user


def _staff_without_perms(client: Client) -> User:
    """Log in a staff user who holds no model permission."""
    user = User.objects.create_user("staff", password="pw", is_staff=True)
    login_verified(client, user)
    return user


def _messages(response: Any) -> list[str]:
    """Return the flash messages queued by the request that produced the test response."""
    return [str(message) for message in get_messages(response.wsgi_request)]


def _csrf_token(html: str) -> str:
    """Extract the CSRF token of the first form of a page."""
    match = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', html)
    assert match is not None
    return match.group(1)


def _import_sonic(api: FakeApi) -> int:
    """Import the sample game through the service and return its local id."""
    return catalog_services.import_game(screenscraper_id=3, system_id=1, client=api.client())


def _assert_no_secret(text: str) -> None:
    """Fail if a password of the settings appears in the text."""
    for secret in SECRETS:
        assert secret not in text


# parsing


def _jeu(**fields: Any) -> dict[str, Any]:
    """Return a minimal jeuInfos payload with the given fields on the game."""
    return {"response": {"jeu": {"id": "9", "noms": [{"region": "eu", "text": "Titre"}], **fields}}}


def test_parse_game_sample() -> None:
    """The sample payload parses into the expected game."""
    info = parsing.parse_game(SAMPLE)

    assert info is not None
    assert info.id == 3
    assert info.title == "Sonic the Hedgehog"
    assert info.system_id == 1
    assert info.system_name == "Megadrive"
    assert info.publisher == "Sega"
    assert info.developer == "Sonic Team"
    assert info.players == "1"
    assert info.release_date == date(1991, 6, 23)
    assert info.synopsis == "Le Dr Robotnik a volé les Émeraudes du Chaos."
    assert info.rating == 8.5
    assert info.genres == ("Plateforme", "Action")


@pytest.mark.parametrize(
    ("noms", "expected"),
    [
        ([{"region": "jp", "text": "JP"}, {"region": "us", "text": "US"}], "US"),
        ([{"region": "us", "text": "US"}, {"region": "eu", "text": "EU"}], "EU"),
        ([{"region": "eu", "text": "EU"}, {"region": "fr", "text": "FR"}], "FR"),
        ([{"region": "us", "text": "US"}, {"region": "wor", "text": "WOR"}], "WOR"),
        ([{"region": "jp", "text": "JP"}], "JP"),
        ([{"region": "xx", "text": "Autre"}], "Autre"),
    ],
)
def test_parse_game_title_region_preference(noms: list[dict[str, str]], expected: str) -> None:
    """The title follows the region order fr, eu, wor, us, then any other region."""
    info = parsing.parse_game({"response": {"jeu": {"id": "9", "noms": noms}}})

    assert info is not None
    assert info.title == expected


@pytest.mark.parametrize(
    ("synopsis", "expected"),
    [
        (
            [{"langue": "en", "text": "English"}, {"langue": "fr", "text": "Français"}],
            "Français",
        ),
        ([{"langue": "en", "text": "English"}], "English"),
        ([{"langue": "de", "text": "Deutsch"}], "Deutsch"),
        ([], ""),
    ],
)
def test_parse_game_synopsis_prefers_french_then_english(
    synopsis: list[dict[str, str]], expected: str
) -> None:
    """The synopsis is French first, then English, then any language, else empty."""
    info = parsing.parse_game(_jeu(synopsis=synopsis))

    assert info is not None
    assert info.synopsis == expected


@pytest.mark.parametrize(
    ("dates", "expected"),
    [
        (
            [{"region": "us", "text": "1991-06-23"}, {"region": "fr", "text": "1992-01-02"}],
            date(1992, 1, 2),
        ),
        (
            [{"region": "jp", "text": "1991-07-26"}, {"region": "us", "text": "1991-06-23"}],
            date(1991, 6, 23),
        ),
        ([{"region": "eu", "text": "1991"}], date(1991, 1, 1)),
        ([{"region": "eu", "text": "1991-06"}], date(1991, 6, 1)),
        ([{"region": "eu", "text": "1991-13-45"}], None),
        ([{"region": "eu", "text": "n'importe quoi"}], None),
        ([], None),
    ],
)
def test_parse_game_release_date(dates: list[dict[str, str]], expected: date | None) -> None:
    """The release date follows the region order and accepts partial or invalid dates."""
    info = parsing.parse_game(_jeu(dates=dates))

    assert info is not None
    assert info.release_date == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("0", 0.0),
        ("1", 0.5),
        ("17", 8.5),
        ("20", 10.0),
        ("13,5", 6.8),
        ("-1", None),
        ("21", None),
        ("abc", None),
        ("", None),
    ],
)
def test_normalize_rating_out_of_20_to_0_10(raw: str, expected: float | None) -> None:
    """A note out of 20 becomes 0-10 with one decimal; out-of-range or junk gives None."""
    assert parsing.normalize_rating({"text": raw}) == expected


def test_normalize_rating_missing_is_none() -> None:
    """A missing note gives None."""
    assert parsing.normalize_rating(None) is None
    info = parsing.parse_game(_jeu())
    assert info is not None
    assert info.rating is None


def test_parse_game_genres_french_first_without_duplicates() -> None:
    """Genres use the French name, fall back to English and are deduplicated."""
    genres = [
        {"noms": [{"langue": "en", "text": "Platform"}, {"langue": "fr", "text": "Plateforme"}]},
        {"noms": [{"langue": "en", "text": "Action"}]},
        {"noms": [{"langue": "fr", "text": "Plateforme"}]},
        {"noms": []},
    ]

    info = parsing.parse_game(_jeu(genres=genres))

    assert info is not None
    assert info.genres == ("Plateforme", "Action")


def test_parse_game_sample_english_texts() -> None:
    """The sample gives its English synopsis and each genre paired with its English name."""
    info = parsing.parse_game(SAMPLE)

    assert info is not None
    assert info.synopsis_en == "Dr. Robotnik has stolen the Chaos Emeralds."
    assert info.genres_en == (("Plateforme", "Platform"), ("Action", "Action"))


@pytest.mark.parametrize(
    ("synopsis", "expected_fr", "expected_en"),
    [
        ([{"langue": "fr", "text": "Français"}], "Français", ""),
        ([{"langue": "en", "text": " English "}], "English", "English"),
        ([{"langue": "de", "text": "Deutsch"}], "Deutsch", ""),
        ([{"langue": "en", "text": "  "}, {"langue": "fr", "text": "Français"}], "Français", ""),
        ([], "", ""),
        ("pas une liste", "", ""),
    ],
)
def test_parse_game_synopsis_en_is_the_english_text_only(
    synopsis: Any, expected_fr: str, expected_en: str
) -> None:
    """synopsis_en holds only an English synopsis, never another language, else empty."""
    info = parsing.parse_game(_jeu(synopsis=synopsis))

    assert info is not None
    assert info.synopsis == expected_fr
    assert info.synopsis_en == expected_en


def test_parse_game_genres_en_pairs_with_the_picked_name() -> None:
    """genres_en pairs the name _genres picks with its English name, first one kept."""
    genres = [
        {"noms": [{"langue": "fr", "text": "Plateforme"}]},
        {"noms": [{"langue": "en", "text": "Shooter"}, {"langue": "fr", "text": "Tir"}]},
        {"noms": [{"langue": "en", "text": "Action"}]},
        {"noms": [{"langue": "fr", "text": "Tir"}, {"langue": "en", "text": "Shoot'em up"}]},
        {"noms": [{"langue": "en", "text": ""}, {"langue": "fr", "text": "Course"}]},
        "pas un genre",
    ]

    info = parsing.parse_game(_jeu(genres=genres))

    assert info is not None
    assert info.genres == ("Plateforme", "Tir", "Action", "Course")
    assert info.genres_en == (("Tir", "Shooter"), ("Action", "Action"))


@pytest.mark.parametrize("raw", [None, [], "texte"])
def test_parse_game_without_genres_has_no_english_genres(raw: Any) -> None:
    """A game without genres, or with junk instead, has empty genres_en."""
    info = parsing.parse_game(_jeu(genres=raw))

    assert info is not None
    assert info.genres_en == ()


def test_parse_game_media_mapping_and_region_preference() -> None:
    """The sample's media map to local kinds, keeping the preferred region and type."""
    info = parsing.parse_game(SAMPLE)

    assert info is not None
    kinds = [media.kind for media in info.medias]
    assert kinds == [
        "box_2d",
        "box_3d",
        "wheel",
        "screenshot",
        "screenshot",
        "title_screen",
        "fanart",
        "support",
        "video",
        "manual",
    ]
    by_kind = {media.kind: media for media in info.medias}
    assert "box-2D(eu)" in unquote(by_kind["box_2d"].url)
    assert by_kind["video"].url.endswith("media=video-normalized")
    assert by_kind["video"].fallback_url is not None
    assert by_kind["video"].fallback_url.endswith("media=video")
    assert "mediaManuelJeu.php" in by_kind["manual"].url


def test_parse_game_box_2d_prefers_french_then_european() -> None:
    """Between box-2D entries the region order fr, eu, wor, us, jp decides."""
    medias = [
        {"type": "box-2D", "region": "jp", "url": "https://x/jp"},
        {"type": "box-2D", "region": "us", "url": "https://x/us"},
        {"type": "box-2D", "region": "fr", "url": "https://x/fr"},
        {"type": "box-2D", "region": "eu", "url": "https://x/eu"},
    ]

    selected = parsing.select_medias(medias)

    assert [(m.kind, m.url) for m in selected] == [("box_2d", "https://x/fr")]
    assert parsing.select_medias(medias[:2])[0].url == "https://x/us"


def test_parse_game_keeps_at_most_four_screenshots_of_the_best_regions() -> None:
    """Six screenshots give four, taken from the preferred regions first."""
    medias = [
        {"type": "ss", "region": "jp", "url": "https://x/jp1"},
        {"type": "ss", "region": "jp", "url": "https://x/jp2"},
        *({"type": "ss", "region": "fr", "url": f"https://x/fr{i}"} for i in range(1, 5)),
    ]

    screenshots = [m for m in parsing.select_medias(medias) if m.kind == "screenshot"]

    assert len(screenshots) == parsing.MAX_SCREENSHOTS == 4
    assert {m.url for m in screenshots} == {f"https://x/fr{i}" for i in range(1, 5)}


def test_parse_game_video_falls_back_to_plain_video() -> None:
    """Without a normalized video the plain video is used; with both, the normalized one wins."""
    plain = {"type": "video", "region": "wor", "url": "https://x/plain"}
    normalized = {"type": "video-normalized", "region": "wor", "url": "https://x/norm"}

    assert [m.url for m in parsing.select_medias([plain])] == ["https://x/plain"]
    assert [m.url for m in parsing.select_medias([plain, normalized])] == ["https://x/norm"]


def test_parse_game_ignores_unknown_media_types_and_entries_without_url() -> None:
    """Unknown types, empty URLs and non-string URLs are dropped."""
    medias = [
        {"type": "bezel-16-9", "region": "wor", "url": "https://x/bezel"},
        {"type": "ss", "region": "wor", "url": ""},
        {"type": "ss", "region": "wor", "url": 12},
        {"type": "ss", "region": "wor"},
        "not a dict",
    ]

    assert parsing.select_medias(medias) == ()


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        "texte",
        {},
        {"response": {}},
        {"response": {"jeu": {}}},
        {"response": {"jeu": {"id": "5"}}},
        {"response": {"jeu": {"noms": [{"region": "eu", "text": "Sans id"}]}}},
        {"response": {"jeu": {"id": "x", "noms": [{"region": "eu", "text": "Id cassé"}]}}},
    ],
)
def test_parse_game_unusable_payload_is_none(payload: Any) -> None:
    """A payload without a usable id and title gives None instead of raising."""
    assert parsing.parse_game(payload) is None


def test_parse_search_results() -> None:
    """A search payload gives results with system, year and cover URL."""
    results = parsing.parse_search(SEARCH_PAYLOAD)

    assert len(results) == 1
    assert results[0].id == 3
    assert results[0].title == "Sonic the Hedgehog"
    assert results[0].system_id == 1
    assert results[0].system_name == "Megadrive"
    assert results[0].year == 1991
    assert results[0].cover_url == parsing.strip_credentials(SECRET_MEDIA_URL)
    assert results[0].cover_url is not None
    assert not parsing.has_credentials(results[0].cover_url)


def test_parse_search_skips_entries_without_id_or_title() -> None:
    """Entries without an id or a title are ignored; a lone dict is a one-item list."""
    payload = {
        "response": {
            "jeux": [
                {"noms": [{"region": "eu", "text": "Sans id"}]},
                {"id": "4"},
                {"id": "5", "noms": [{"region": "eu", "text": "Bon"}]},
            ]
        }
    }

    assert [r.id for r in parsing.parse_search(payload)] == [5]
    lone = {"response": {"jeux": {"id": "6", "noms": [{"region": "eu", "text": "Seul"}]}}}
    assert [r.id for r in parsing.parse_search(lone)] == [6]
    assert parsing.parse_search(None) == []


def test_parse_systems_sorted_and_defensive() -> None:
    """Systems are sorted by name and invalid entries are skipped."""
    payload = {
        "response": {
            "systemes": [
                {"id": "2", "noms": {"nom_eu": "Zeta"}},
                {"id": "1", "noms": {"noms_commun": "Alpha, Autre"}},
                {"id": "x", "noms": {"nom_eu": "Cassé"}},
                {"id": "3", "noms": {}},
            ]
        }
    }

    assert [(s.id, s.name) for s in parsing.parse_systems(payload)] == [(1, "Alpha"), (2, "Zeta")]
    assert parsing.parse_systems("rien") == []


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"response": {"ssuser": {"maxrequestspermin": "30"}}}, 30),
        ({"response": {"ssuser": {"maxrequestspermin": "0"}}}, None),
        ({"response": {"ssuser": {}}}, None),
        (None, None),
    ],
)
def test_parse_max_requests_per_minute(payload: Any, expected: int | None) -> None:
    """The per-minute request quota is read, or None when absent or zero."""
    assert parsing.parse_max_requests_per_minute(payload) == expected


# client: errors


@pytest.mark.parametrize(
    ("status", "error", "fragment"),
    [
        (400, BadRequestError, "Requête invalide"),
        (401, ApiClosedError, "fermée"),
        (403, BadCredentialsError, "Identifiants"),
        (404, GameNotFoundOnScreenScraperError, "introuvable"),
        (423, ApiClosedError, "fermée"),
        (426, SoftwareBlacklistedError, "liste noire"),
        (429, RateLimitedError, "Trop de requêtes"),
        (430, QuotaExceededError, "Quota"),
        (431, TooManyUnknownError, "Trop d'éléments"),
    ],
)
def test_http_status_maps_to_typed_french_error(
    api: FakeApi, status: int, error: type[ScreenScraperError], fragment: str
) -> None:
    """Each documented HTTP status raises its own typed error with a French message."""
    api.status = status

    with pytest.raises(error) as raised:
        api.client().get_game(game_id=3)

    assert type(raised.value) is error
    assert fragment in raised.value.message
    assert str(raised.value) == raised.value.message
    _assert_no_secret(raised.value.message)


def test_http_500_is_unavailable_with_the_status_code(api: FakeApi) -> None:
    """An undocumented error status raises UnavailableError mentioning the code."""
    api.status = 500

    with pytest.raises(UnavailableError) as raised:
        api.client().get_game(game_id=3)

    assert "500" in raised.value.message


def test_search_with_404_is_an_empty_cached_result(api: FakeApi) -> None:
    """A 404 on a search means no result, and that answer is cached."""
    api.status = 404
    client = api.client()

    assert client.search_games(name="introuvable", system_id=None) == []
    assert client.search_games(name="introuvable", system_id=None) == []
    assert api.count("jeuRecherche.php") == 1


def test_not_configured_makes_no_request(api: FakeApi, settings: Settings) -> None:
    """With empty settings every call raises NotConfiguredError before any HTTP request."""
    settings.SCREENSCRAPER_DEVID = ""

    with pytest.raises(NotConfiguredError) as raised:
        api.client().search_games(name="sonic", system_id=None)

    assert "SCREENSCRAPER_" in raised.value.message
    assert api.requests == []


def test_json_garbage_on_200_is_unavailable() -> None:
    """A 200 answer that is not JSON raises UnavailableError."""
    client, _ = _client_for(lambda request: httpx.Response(200, text="<html>Maintenance</html>"))

    with pytest.raises(UnavailableError):
        client.get_game(game_id=3)


def test_plain_text_not_found_on_200_is_game_not_found() -> None:
    """ScreenScraper answers 'jeu non trouvé' as plain text: that is a not-found error."""
    client, _ = _client_for(lambda request: httpx.Response(200, text="Erreur : Jeu non trouvée !"))

    with pytest.raises(GameNotFoundOnScreenScraperError):
        client.get_game(game_id=3)


def test_get_game_unusable_payload_is_not_found(api: FakeApi) -> None:
    """A JSON answer without a game raises GameNotFoundOnScreenScraperError."""
    api.game = {"response": {}}

    with pytest.raises(GameNotFoundOnScreenScraperError):
        api.client().get_game(game_id=3)


# client: secrets


def test_network_failure_never_leaks_secrets(caplog: pytest.LogCaptureFixture) -> None:
    """A transport error that embeds the URL leaks no password in the error or the logs."""

    def handler(request: httpx.Request) -> httpx.Response:
        """Fail the way a network layer does, with the full URL in the message."""
        raise httpx.ConnectError(f"cannot connect to {request.url}")

    client, _ = _client_for(handler)
    caplog.set_level(logging.DEBUG)

    with pytest.raises(UnavailableError) as raised:
        client.search_games(name="sonic", system_id=None)

    _assert_no_secret(str(raised.value))
    _assert_no_secret(raised.value.message)
    _assert_no_secret(caplog.text)
    assert raised.value.__suppress_context__


def test_timeout_never_leaks_secrets(caplog: pytest.LogCaptureFixture) -> None:
    """A timeout carrying the URL gives UnavailableError without any password."""

    def handler(request: httpx.Request) -> httpx.Response:
        """Time out with the URL in the message."""
        raise httpx.ReadTimeout(f"timed out: {request.url}")

    client, _ = _client_for(handler)
    caplog.set_level(logging.DEBUG)

    with pytest.raises(UnavailableError) as raised:
        client.get_game(game_id=3)

    _assert_no_secret(str(raised.value))
    _assert_no_secret(caplog.text)


def test_non_json_answer_echoing_secrets_is_redacted_in_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A garbage answer that echoes credentials is logged with them redacted."""
    body = f"Erreur devpassword={DEV_PASSWORD}&sspassword={USER_PASSWORD}&devid={DEV_ID}"
    client, _ = _client_for(lambda request: httpx.Response(200, text=body))
    caplog.set_level(logging.DEBUG)

    with pytest.raises(UnavailableError) as raised:
        client.get_game(game_id=3)

    _assert_no_secret(str(raised.value))
    _assert_no_secret(caplog.text)
    assert DEV_ID not in caplog.text


def test_successful_calls_leave_no_secret_in_logs(
    api: FakeApi, caplog: pytest.LogCaptureFixture
) -> None:
    """Even at DEBUG level, calls and downloads log no password (httpx loggers stay quiet)."""
    caplog.set_level(logging.DEBUG)
    client = api.client()

    client.list_systems()
    client.search_games(name="sonic", system_id=1)
    info = client.get_game(game_id=3, system_id=1)
    client.download_media(info.medias[0].url, kind="box_2d")

    _assert_no_secret(caplog.text)
    assert "HTTP Request" not in caplog.text
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING


def test_redact_and_safe_url() -> None:
    """redact masks credential parameters; safe_url keeps only host and path."""
    text = f"https://x/y?devid={DEV_ID}&devpassword={DEV_PASSWORD}&ssid=u&sspassword=p&a=1"

    redacted = client_module.redact(text)

    assert "devpassword=***" in redacted
    assert "sspassword=***" in redacted
    assert "a=1" in redacted
    assert DEV_PASSWORD not in redacted
    assert client_module.safe_url(SECRET_MEDIA_URL) == "api.screenscraper.fr/api2/mediaJeu.php"


def test_credentials_are_sent_as_query_parameters(api: FakeApi) -> None:
    """The API call carries the credentials; empty optional ones are left out."""
    api.client().search_games(name="sonic", system_id=1)

    params = api.last("jeuRecherche.php").url.params
    assert params["devid"] == DEV_ID
    assert params["devpassword"] == DEV_PASSWORD
    assert params["softname"] == "undervolt-test"
    assert params["ssid"] == USER_ID
    assert params["sspassword"] == USER_PASSWORD
    assert params["output"] == "json"
    assert params["recherche"] == "sonic"
    assert params["systemeid"] == "1"


def test_empty_user_credentials_are_not_sent(api: FakeApi, settings: Settings) -> None:
    """Without a user account (ssid, sspassword) the call is made anonymously."""
    settings.SCREENSCRAPER_SSID = ""
    settings.SCREENSCRAPER_SSPASSWORD = ""

    api.client().search_games(name="sonic", system_id=None)

    params = api.last("jeuRecherche.php").url.params
    assert "ssid" not in params
    assert "sspassword" not in params
    assert "systemeid" not in params


# client: cache and throttle


def test_list_systems_is_cached(api: FakeApi) -> None:
    """A second list_systems call makes no HTTP request, even from a new client."""
    first = api.client().list_systems()
    second = api.client().list_systems()

    assert [s.name for s in first] == ["Master System", "Megadrive"]
    assert second == first
    assert api.count("systemesListe.php") == 1


def test_search_games_is_cached_per_normalized_query(api: FakeApi) -> None:
    """The same search (case and spaces aside) hits the API once; another system hits it again."""
    client = api.client()

    first = client.search_games(name="sonic", system_id=None)
    again = client.search_games(name="  SONIC ", system_id=None)
    other_system = client.search_games(name="sonic", system_id=1)

    assert again == first
    assert other_system == first
    assert api.count("jeuRecherche.php") == 2


def test_get_game_is_cached(api: FakeApi) -> None:
    """A second get_game call for the same game and system makes no HTTP request."""
    client = api.client()

    first = client.get_game(game_id=3, system_id=1)
    second = client.get_game(game_id=3, system_id=1)

    assert first == second
    assert api.count("jeuInfos.php") == 1


def test_requests_are_throttled_to_the_user_quota(api: FakeApi) -> None:
    """Two quick calls sleep so that they stay under maxrequestspermin."""
    api.max_per_min = 20
    client = api.client()

    client.get_game(game_id=3)
    client.get_game(game_id=4)

    assert len(api.sleeps) == 1
    assert 0 < api.sleeps[0] <= 3.0
    assert api.count("ssuserInfos.php") == 1


# client: download_media


@pytest.mark.parametrize(
    "url",
    [
        "http://api.screenscraper.fr/api2/mediaJeu.php",
        "ftp://api.screenscraper.fr/a.png",
        "https://evil.example.com/a.png",
        "https://screenscraper.fr.evil.com/a.png",
        "https://notscreenscraper.fr/a.png",
        "https://api.screenscraper.fr@evil.example.com/a.png",
        "https://user@api.screenscraper.fr/a.png",
        "https://api.screenscraper.fr:8443/a.png",
        "https://127.0.0.1/a.png",
        "https://localhost/a.png",
        "file:///etc/passwd",
        "//evil.example.com/a.png",
        "",
    ],
)
def test_download_media_refuses_unsafe_urls_without_any_request(url: str) -> None:
    """http, foreign hosts, userinfo, odd ports and other schemes are refused before any request."""
    client, seen = _client_for(lambda request: httpx.Response(200, content=_image()))

    with pytest.raises(MediaDownloadError):
        client.download_media(url, kind="box_3d")

    assert seen == []


@pytest.mark.parametrize(
    "target",
    [
        "https://evil.example.com/x.png",
        "http://api.screenscraper.fr/x.png",
        "https://api.screenscraper.fr.evil.com/x.png",
        "https://127.0.0.1/x.png",
    ],
)
def test_download_media_refuses_redirect_to_foreign_host(target: str) -> None:
    """A redirect to a foreign or downgraded host is refused and never requested."""

    def handler(request: httpx.Request) -> httpx.Response:
        """Redirect every request to the target."""
        return httpx.Response(302, headers={"location": target})

    client, seen = _client_for(handler)

    with pytest.raises(MediaDownloadError):
        client.download_media("https://api.screenscraper.fr/a", kind="box_3d")

    assert [str(r.url.copy_with(query=None)) for r in seen] == ["https://api.screenscraper.fr/a"]


def test_download_media_follows_redirect_within_screenscraper() -> None:
    """A redirect to another screenscraper.fr host (absolute or relative) is followed."""

    def handler(request: httpx.Request) -> httpx.Response:
        """Redirect twice inside screenscraper.fr, then serve the image."""
        if request.url.path == "/a":
            return httpx.Response(302, headers={"location": "https://neoclone.screenscraper.fr/b"})
        if request.url.path == "/b":
            return httpx.Response(301, headers={"location": "/c.png"})
        return httpx.Response(200, content=_image())

    client, seen = _client_for(handler)

    media = client.download_media("https://api.screenscraper.fr/a", kind="box_3d")

    assert media.extension == "webp"
    assert [r.url.host for r in seen] == [
        "api.screenscraper.fr",
        "neoclone.screenscraper.fr",
        "neoclone.screenscraper.fr",
    ]


def test_download_media_stops_after_too_many_redirects() -> None:
    """An endless redirect loop is cut after MAX_REDIRECTS redirects."""
    client, seen = _client_for(
        lambda request: httpx.Response(302, headers={"location": "https://api.screenscraper.fr/a"})
    )

    with pytest.raises(MediaDownloadError, match="redirections"):
        client.download_media("https://api.screenscraper.fr/a", kind="wheel")

    assert len(seen) == client_module.MAX_REDIRECTS + 1


def test_download_media_non_200_is_refused() -> None:
    """A non-200 answer is refused with the status in the message."""
    client, _ = _client_for(lambda request: httpx.Response(404))

    with pytest.raises(MediaDownloadError, match="404"):
        client.download_media("https://api.screenscraper.fr/a", kind="wheel")


def test_download_media_network_error_leaks_no_secret(caplog: pytest.LogCaptureFixture) -> None:
    """A network error on a media URL carrying credentials leaks nothing."""

    def handler(request: httpx.Request) -> httpx.Response:
        """Fail with the URL in the message."""
        raise httpx.ConnectError(f"cannot connect to {request.url}")

    client, _ = _client_for(handler)
    caplog.set_level(logging.DEBUG)

    with pytest.raises(MediaDownloadError) as raised:
        client.download_media(SECRET_MEDIA_URL, kind="box_2d")

    _assert_no_secret(str(raised.value))
    _assert_no_secret(caplog.text)


def test_download_media_aborts_when_declared_size_is_over_the_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A declared Content-Length above the cap is refused."""
    monkeypatch.setattr(client_module, "IMAGE_MAX_BYTES", 1024)
    client, _ = _client_for(
        lambda request: httpx.Response(200, headers={"content-length": "2048"}, content=b"x" * 10)
    )

    with pytest.raises(MediaDownloadError, match="volumineux"):
        client.download_media("https://api.screenscraper.fr/a", kind="wheel")


def test_download_media_aborts_streamed_body_over_the_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A streamed body without Content-Length is cut once it passes the cap."""
    monkeypatch.setattr(client_module, "IMAGE_MAX_BYTES", 1024)
    client, _ = _client_for(
        lambda request: httpx.Response(200, content=iter([b"x" * 600, b"x" * 600]))
    )

    with pytest.raises(MediaDownloadError, match="volumineux"):
        client.download_media("https://api.screenscraper.fr/a", kind="wheel")


def test_download_media_size_cap_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    """A file of exactly the cap is accepted; one byte more is refused."""
    monkeypatch.setattr(client_module, "VIDEO_MAX_BYTES", 64)
    exact = FAKE_MP4[:12] + b"\x00" * 52
    client, _ = _client_for(lambda request: httpx.Response(200, content=exact))
    media = client.download_media("https://api.screenscraper.fr/a", kind="video")
    assert media.path.read_bytes() == exact

    over, _ = _client_for(lambda request: httpx.Response(200, content=exact + b"\x00"))
    with pytest.raises(MediaDownloadError, match="volumineux"):
        over.download_media("https://api.screenscraper.fr/a", kind="video")


@pytest.mark.parametrize(
    "kind", ["box_2d", "box_3d", "wheel", "screenshot", "title_screen", "fanart", "support"]
)
@pytest.mark.parametrize(
    "data",
    [
        b"this is not an image",
        b"<html><script>alert(1)</script></html>",
        FAKE_PDF,
        FAKE_MP4,
        b"",
        _image()[:20],
    ],
)
def test_download_media_rejects_non_image_bytes_for_image_kinds(kind: str, data: bytes) -> None:
    """Bytes that are not a readable image are refused for every image kind."""
    client, _ = _client_for(lambda request: httpx.Response(200, content=data))

    with pytest.raises(MediaDownloadError):
        client.download_media("https://api.screenscraper.fr/a", kind=kind)


def test_download_media_rejects_oversized_dimensions(monkeypatch: pytest.MonkeyPatch) -> None:
    """An image with too many pixels is refused."""
    monkeypatch.setattr(client_module, "MAX_IMAGE_PIXELS", 10)
    client, _ = _client_for(lambda request: httpx.Response(200, content=_image(size=(8, 8))))

    with pytest.raises(MediaDownloadError, match="dimensions"):
        client.download_media("https://api.screenscraper.fr/a", kind="fanart")


@pytest.mark.parametrize(
    "data", [b"", b"\x00\x00\x00\x18moov" + b"\x00" * 20, b"<html>vid</html>", b"\x89PNG\r\n\x1a\n"]
)
def test_download_media_rejects_bad_mp4(data: bytes) -> None:
    """A video without the ftyp marker is refused."""
    client, _ = _client_for(lambda request: httpx.Response(200, content=data))

    with pytest.raises(MediaDownloadError, match="MP4"):
        client.download_media("https://api.screenscraper.fr/a", kind="video")


def test_download_media_accepts_mp4_as_is() -> None:
    """A valid MP4 is returned untouched with the mp4 extension."""
    client, _ = _client_for(lambda request: httpx.Response(200, content=FAKE_MP4))

    media = client.download_media("https://api.screenscraper.fr/a", kind="video")

    assert (media.kind, media.extension, media.path.read_bytes()) == ("video", "mp4", FAKE_MP4)
    assert media.path.parent == WORK_DIR["path"]


@pytest.mark.parametrize("data", [b"", b"<html>manuel</html>", b" %PDF-1.4", _image()])
def test_download_media_rejects_bad_pdf(data: bytes) -> None:
    """A manual that does not start with %PDF- is refused."""
    client, _ = _client_for(lambda request: httpx.Response(200, content=data))

    with pytest.raises(MediaDownloadError, match="PDF"):
        client.download_media("https://api.screenscraper.fr/a", kind="manual")


def test_download_media_accepts_pdf_as_is() -> None:
    """A valid PDF is returned untouched with the pdf extension."""
    client, _ = _client_for(lambda request: httpx.Response(200, content=FAKE_PDF))

    media = client.download_media("https://api.screenscraper.fr/a", kind="manual")

    assert (media.kind, media.extension, media.path.read_bytes()) == ("manual", "pdf", FAKE_PDF)


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "GIF", "BMP"])
def test_download_media_reencodes_opaque_images_to_webp(fmt: str) -> None:
    """A valid opaque image comes back as WebP, re-encoded."""
    original = _image(fmt=fmt)
    client, _ = _client_for(lambda request: httpx.Response(200, content=original))

    media = client.download_media("https://api.screenscraper.fr/a", kind="screenshot")

    assert media.kind == "screenshot"
    assert media.extension == "webp"
    assert media.path.read_bytes() != original
    with Image.open(media.path) as image:
        assert image.format == "WEBP"
        assert image.size == (8, 8)
    assert _leftovers() == [media.path.name]


def test_download_media_keeps_transparency_as_png() -> None:
    """An image with an alpha channel is re-encoded as PNG."""
    client, _ = _client_for(lambda request: httpx.Response(200, content=_image(mode="RGBA")))

    media = client.download_media("https://api.screenscraper.fr/a", kind="wheel")

    assert media.extension == "png"
    with Image.open(media.path) as image:
        assert image.format == "PNG"
        assert image.mode == "RGBA"


def test_download_media_strips_data_appended_to_an_image() -> None:
    """Bytes smuggled after a valid image do not survive the re-encoding."""
    polyglot = _image() + b"<script>alert(1)</script>%PDF-1.4"
    client, _ = _client_for(lambda request: httpx.Response(200, content=polyglot))

    media = client.download_media("https://api.screenscraper.fr/a", kind="fanart")

    content = media.path.read_bytes()
    assert b"<script>" not in content
    assert b"%PDF" not in content


# catalog services


@pytest.mark.parametrize(
    "name", ["SCREENSCRAPER_DEVID", "SCREENSCRAPER_DEVPASSWORD", "SCREENSCRAPER_SOFTNAME"]
)
def test_is_enabled_needs_the_three_required_settings(settings: Settings, name: str) -> None:
    """The feature is enabled only when devid, devpassword and softname are all filled in."""
    assert catalog_services.is_enabled() is True

    setattr(settings, name, "")

    assert catalog_services.is_enabled() is False


def test_is_enabled_without_user_account(settings: Settings) -> None:
    """The user account (ssid, sspassword) is optional."""
    settings.SCREENSCRAPER_SSID = ""
    settings.SCREENSCRAPER_SSPASSWORD = ""

    assert catalog_services.is_enabled() is True


def test_is_disabled_when_every_setting_is_empty(settings: Settings) -> None:
    """With every SCREENSCRAPER_* setting empty the feature reports disabled."""
    for name in (
        "SCREENSCRAPER_DEVID",
        "SCREENSCRAPER_DEVPASSWORD",
        "SCREENSCRAPER_SOFTNAME",
        "SCREENSCRAPER_SSID",
        "SCREENSCRAPER_SSPASSWORD",
    ):
        setattr(settings, name, "")

    assert catalog_services.is_enabled() is False


@pytest.mark.django_db
def test_import_game_creates_game_media_and_genres(api: FakeApi) -> None:
    """The import stores metadata, every media as a local file, and the genres."""
    game_id = _import_sonic(api)

    detail = games_services.get_game_detail(game_id)
    assert detail.title == "Sonic the Hedgehog"
    assert detail.platform == "Megadrive"
    assert detail.release_date == date(1991, 6, 23)
    assert detail.publisher == "Sega"
    assert detail.developer == "Sonic Team"
    assert detail.players == "1"
    assert detail.synopsis == "Le Dr Robotnik a volé les Émeraudes du Chaos."
    assert detail.community_rating == 8.5
    assert detail.screenscraper_id == 3
    assert detail.screenscraper_system_id == 1
    assert detail.image_url is not None
    assert set(detail.media) == {
        "box_3d",
        "wheel",
        "screenshot",
        "title_screen",
        "fanart",
        "support",
        "video",
        "manual",
    }
    assert len(detail.media["screenshot"]) == 2
    urls = [detail.image_url, *(url for urls in detail.media.values() for url in urls)]
    assert all(url.startswith("/media/") for url in urls if url)
    assert detail.media["video"][0].endswith(".mp4")
    assert detail.media["manual"][0].endswith(".pdf")
    genres = tags_services.tags_for_games([game_id])[game_id]
    assert [tag.name for tag in genres] == ["Action", "Plateforme"]


@pytest.mark.django_db
def test_import_game_twice_updates_without_duplicates(
    api: FakeApi, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
) -> None:
    """Importing the same game twice keeps one game, one set of genres and drops old files."""
    first = _import_sonic(api)
    old = games_services.get_game_detail(first)
    old_names = [url.removeprefix("/media/") for urls in old.media.values() for url in urls]
    assert old_names
    cache.clear()

    with django_capture_on_commit_callbacks(execute=True):
        second = _import_sonic(api)

    assert second == first
    assert games_services.list_games().count() == 1
    assert len(tags_services.list_tags()) == 2
    assert not any(default_storage.exists(name) for name in old_names)
    assert all(
        default_storage.exists(url.removeprefix("/media/"))
        for urls in games_services.get_game_detail(second).media.values()
        for url in urls
    )


def _assert_nothing_imported(stored_before: set[str]) -> None:
    """Assert that no game, tag or stored file was created."""
    assert games_services.list_games().count() == 0
    assert tags_services.list_tags() == []
    assert _stored() == stored_before


@pytest.mark.django_db
def test_import_game_with_failing_media_is_cancelled_and_names_every_failure(
    api: FakeApi, caplog: pytest.LogCaptureFixture
) -> None:
    """A media that cannot be fetched cancels the import; the message lists every failed kind."""
    api.failing = {"media=ss2", "mediaManuelJeu.php"}
    api.junk = {"media=fanart"}
    caplog.set_level(logging.DEBUG)
    before = _stored()

    with pytest.raises(IncompleteImportError) as raised:
        _import_sonic(api)

    message = raised.value.message
    assert message.startswith("Import annulé : médias non récupérés : ")
    assert message.endswith(" Rien n'a été modifié, réessayez.")
    assert "capture d'écran (indisponible (HTTP 500))" in message
    assert "fan art (image invalide)" in message
    assert "manuel (indisponible (HTTP 500))" in message
    assert "vidéo" not in message
    assert "jaquette" not in message
    assert "devpassword" not in caplog.text
    _assert_nothing_imported(before)


@pytest.mark.django_db
def test_import_game_when_every_media_fails_is_cancelled(api: FakeApi) -> None:
    """With every download failing, nothing is created: no game, no cover, no media."""
    api.failing = {"mediaJeu.php", "mediaVideoJeu.php", "mediaManuelJeu.php"}
    before = _stored()

    with pytest.raises(IncompleteImportError) as raised:
        _import_sonic(api)

    for label in ("jaquette", "boîtier 3D", "logo", "écran titre", "support", "vidéo", "manuel"):
        assert f"{label} (indisponible (HTTP 500))" in raised.value.message
    _assert_nothing_imported(before)


@pytest.mark.django_db
def test_import_game_stores_the_system_id_of_the_game(api: FakeApi) -> None:
    """The ScreenScraper system id is stored, even when the caller did not know it."""
    game_id = catalog_services.import_game(screenscraper_id=3, system_id=None, client=api.client())

    assert games_services.get_game_detail(game_id).screenscraper_system_id == 1


@pytest.mark.django_db
def test_import_game_falls_back_to_the_requested_system_id(api: FakeApi) -> None:
    """When the answer has no system id, the one requested is stored."""
    api.game["response"]["jeu"]["systeme"] = {"text": "Megadrive"}

    game_id = catalog_services.import_game(screenscraper_id=3, system_id=7, client=api.client())

    assert games_services.get_game_detail(game_id).screenscraper_system_id == 7


@pytest.mark.django_db
def test_import_game_without_system_name_saves_nothing(api: FakeApi) -> None:
    """A game without a system name fails validation and nothing is saved."""
    del api.game["response"]["jeu"]["systeme"]

    with pytest.raises(ValidationError):
        _import_sonic(api)

    assert games_services.list_games().count() == 0
    assert tags_services.list_tags() == []


@pytest.mark.django_db
def test_import_game_without_genres_creates_no_tag(api: FakeApi) -> None:
    """A game with no genre is imported without creating any tag."""
    api.game["response"]["jeu"]["genres"] = []

    _import_sonic(api)

    assert tags_services.list_tags() == []


@pytest.mark.django_db
def test_import_game_unknown_game_raises_and_saves_nothing(api: FakeApi) -> None:
    """A game ScreenScraper does not know raises its typed error and saves nothing."""
    api.status = 404

    with pytest.raises(GameNotFoundOnScreenScraperError):
        _import_sonic(api)

    assert games_services.list_games().count() == 0


@pytest.mark.django_db
def test_import_game_requests_the_game_with_its_system(api: FakeApi) -> None:
    """The game lookup asks for the game id and the system."""
    _import_sonic(api)

    params = api.last("jeuInfos.php").url.params
    assert params["gameid"] == "3"
    assert params["systemeid"] == "1"


@pytest.mark.django_db
def test_refresh_game_reuses_the_stored_system_id(api: FakeApi) -> None:
    """A refresh asks ScreenScraper for the stored system and keeps the same local game."""
    game_id = catalog_services.import_game(screenscraper_id=3, system_id=None, client=api.client())
    cache.clear()
    api.game["response"]["jeu"]["noms"] = [{"region": "eu", "text": "Sonic 1"}]

    refreshed = catalog_services.refresh_game(game_id=game_id, client=api.client())

    assert refreshed == game_id
    assert api.last("jeuInfos.php").url.params["systemeid"] == "1"
    assert api.last("jeuInfos.php").url.params["gameid"] == "3"
    assert games_services.list_games().count() == 1
    assert games_services.get_game_detail(game_id).title == "Sonic 1"


@pytest.mark.django_db
def test_refresh_game_without_screenscraper_id_raises(api: FakeApi) -> None:
    """A hand-made game cannot be refreshed: a French error and no request."""
    game = games_services.create_game(title="Manuel", platform="PC")

    with pytest.raises(ScreenScraperError) as raised:
        catalog_services.refresh_game(game_id=game.pk, client=api.client())

    assert "pas été importé" in raised.value.message
    assert api.requests == []


@pytest.mark.django_db
def test_refresh_game_unknown_game_raises(api: FakeApi) -> None:
    """An unknown local game raises GameNotFoundError."""
    with pytest.raises(games_services.GameNotFoundError):
        catalog_services.refresh_game(game_id=999999, client=api.client())


# views: access


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url",
    [SEARCH_URL, "/admin/screenscraper/vignette/3/1/"],
)
def test_get_views_redirect_anonymous_to_login(client: Client, api: FakeApi, url: str) -> None:
    """An anonymous visitor is redirected to the admin login and nothing is requested."""
    response = client.get(url)

    assert response.status_code == 302
    assert response["Location"].startswith("/admin/login/")
    assert api.requests == []


@pytest.mark.django_db
@pytest.mark.parametrize("url", [IMPORT_URL, "/admin/screenscraper/actualiser/1/"])
def test_post_views_redirect_anonymous_to_login(client: Client, api: FakeApi, url: str) -> None:
    """An anonymous POST is redirected to the admin login and nothing is requested."""
    response = client.post(url, {"screenscraper_id": 3})

    assert response.status_code == 302
    assert response["Location"].startswith("/admin/login/")
    assert api.requests == []


@pytest.mark.django_db
def test_non_staff_user_is_refused(client: Client, api: FakeApi) -> None:
    """A logged-in user who is not staff is sent to the login, never to the feature."""
    client.force_login(User.objects.create_user("visitor", password="pw"))

    for url in (SEARCH_URL, "/admin/screenscraper/vignette/3/1/"):
        response = client.get(url)
        assert response.status_code == 302
        assert response["Location"].startswith("/admin/login/")
    assert client.post(IMPORT_URL, {"screenscraper_id": 3}).status_code == 302
    assert api.requests == []
    assert games_services.list_games().count() == 0


@pytest.mark.django_db
def test_staff_without_permission_gets_403(client: Client, api: FakeApi) -> None:
    """A staff user without the game permissions gets 403 on every view."""
    _staff_without_perms(client)

    assert client.get(SEARCH_URL, {"nom": "sonic"}).status_code == 403
    assert client.get("/admin/screenscraper/vignette/3/1/").status_code == 403
    assert client.post(IMPORT_URL, {"screenscraper_id": 3, "system_id": 1}).status_code == 403
    assert client.post("/admin/screenscraper/actualiser/1/").status_code == 403
    assert api.requests == []
    assert games_services.list_games().count() == 0


# views: disabled


@pytest.mark.django_db
def test_search_shows_the_disabled_page_when_settings_are_empty(
    client: Client, api: FakeApi, settings: Settings
) -> None:
    """With empty settings the page explains how to configure ScreenScraper."""
    settings.SCREENSCRAPER_DEVID = ""
    _superuser(client)

    response = client.get(SEARCH_URL, {"nom": "sonic"})

    html = response.content.decode()
    assert response.status_code == 200
    assert "ScreenScraper n'est pas configuré" in html
    assert "SCREENSCRAPER_DEVID" in html
    assert 'name="nom"' not in html
    assert api.requests == []


@pytest.mark.django_db
def test_import_shows_the_disabled_page_when_settings_are_empty(
    client: Client, api: FakeApi, settings: Settings
) -> None:
    """With empty settings an import shows the disabled page with a 503 and creates nothing."""
    settings.SCREENSCRAPER_DEVPASSWORD = ""
    _superuser(client)

    response = client.post(IMPORT_URL, {"screenscraper_id": 3, "system_id": 1})

    assert response.status_code == 503
    assert "SCREENSCRAPER_DEVID" in response.content.decode()
    assert api.requests == []
    assert games_services.list_games().count() == 0


@pytest.mark.django_db
def test_thumbnail_and_refresh_when_disabled(
    client: Client, api: FakeApi, settings: Settings
) -> None:
    """With empty settings the thumbnail is a 404 and a refresh POST answers 503."""
    settings.SCREENSCRAPER_SOFTNAME = ""
    _superuser(client)

    assert client.get("/admin/screenscraper/vignette/3/1/").status_code == 404
    refresh = client.post("/admin/screenscraper/actualiser/1/")
    assert refresh.status_code == 503
    assert "SCREENSCRAPER_DEVID" in refresh.content.decode()
    assert api.requests == []


# views: search


@pytest.mark.django_db
def test_search_form_without_query(client: Client, api: FakeApi) -> None:
    """Without a query the form and the system list show, but no result block."""
    _superuser(client)

    response = client.get(SEARCH_URL)

    html = response.content.decode()
    assert response.status_code == 200
    assert "Nom du jeu" in html
    assert "Rechercher" in html
    assert "Tous les systèmes" in html
    assert "Megadrive" in html
    assert "Master System" in html
    assert "Résultats" not in html
    assert api.count("jeuRecherche.php") == 0


@pytest.mark.django_db
def test_search_results_hide_every_remote_url(client: Client, api: FakeApi) -> None:
    """Results show the game with a local thumbnail URL and no raw ScreenScraper URL or secret."""
    _superuser(client)

    response = client.get(SEARCH_URL, {"nom": "sonic", "systeme": "1"})

    html = response.content.decode()
    assert response.status_code == 200
    assert "Résultats" in html
    assert "Sonic the Hedgehog" in html
    assert "Megadrive" in html
    assert "1991" in html
    assert 'src="/admin/screenscraper/vignette/3/1/"' in html
    assert 'name="screenscraper_id" value="3"' in html
    assert 'name="system_id" value="1"' in html
    assert "screenscraper.fr" not in html
    assert "mediaJeu" not in html
    assert "devpassword" not in html
    assert "box-2D" not in html
    _assert_no_secret(html)
    assert DEV_ID not in html
    assert USER_ID not in html
    assert '<option value="1" selected>Megadrive</option>' in html
    assert api.last("jeuRecherche.php").url.params["systemeid"] == "1"


@pytest.mark.django_db
def test_search_without_results(client: Client, api: FakeApi) -> None:
    """A search with no result says so."""
    api.search = {"response": {"jeux": []}}
    _superuser(client)

    html = client.get(SEARCH_URL, {"nom": "zzzzz"}).content.decode()

    assert "Aucun jeu trouvé." in html


@pytest.mark.django_db
@pytest.mark.parametrize(
    "params", [{"nom": "a"}, {"nom": ""}, {"nom": "x" * 101}, {"systeme": "1"}]
)
def test_search_rejects_invalid_query_without_calling_the_api(
    client: Client, api: FakeApi, params: dict[str, str]
) -> None:
    """A name under 2 or over 100 characters, or missing, is a form error and no API search."""
    _superuser(client)

    response = client.get(SEARCH_URL, params)

    html = response.content.decode()
    assert response.status_code == 200
    assert "Aucun jeu trouvé." not in html
    assert "Résultats" not in html
    assert api.count("jeuRecherche.php") == 0


@pytest.mark.django_db
def test_search_accepts_name_length_boundaries(client: Client, api: FakeApi) -> None:
    """A name of 2 and of 100 characters is searched."""
    _superuser(client)

    assert "Résultats" in client.get(SEARCH_URL, {"nom": "ab"}).content.decode()
    assert "Résultats" in client.get(SEARCH_URL, {"nom": "a" * 100}).content.decode()
    assert api.count("jeuRecherche.php") == 2


@pytest.mark.django_db
@pytest.mark.parametrize("systeme", ["abc", "0", "-1"])
def test_search_rejects_invalid_system_id(client: Client, api: FakeApi, systeme: str) -> None:
    """A system id that is not a positive integer is a form error and no API search."""
    _superuser(client)

    response = client.get(SEARCH_URL, {"nom": "sonic", "systeme": systeme})

    assert response.status_code == 200
    assert "Résultats" not in response.content.decode()
    assert api.count("jeuRecherche.php") == 0


@pytest.mark.django_db
def test_search_api_error_shows_a_french_message(client: Client, api: FakeApi) -> None:
    """An API error is shown to the admin as a French message, with status 200."""
    api.status = 429
    _superuser(client)

    response = client.get(SEARCH_URL, {"nom": "sonic"})

    assert response.status_code == 200
    assert "Trop de requêtes vers ScreenScraper" in response.content.decode()


@pytest.mark.django_db
def test_search_marks_an_already_imported_game(client: Client, api: FakeApi) -> None:
    """A game already in the database shows 'Déjà importé' and a link, not an import button."""
    game_id = _import_sonic(api)
    _superuser(client)

    html = client.get(SEARCH_URL, {"nom": "sonic"}).content.decode()

    assert "Déjà importé" in html
    assert f'href="/admin/reviews/review/add/?game={game_id}"' in html
    assert 'action="/admin/screenscraper/importer/"' not in html


@pytest.mark.django_db
def test_search_shows_the_import_button_for_a_new_game(client: Client, api: FakeApi) -> None:
    """A game not yet imported shows the import form and no 'Déjà importé'."""
    _superuser(client)

    html = client.get(SEARCH_URL, {"nom": "sonic"}).content.decode()

    assert "Déjà importé" not in html
    assert 'action="/admin/screenscraper/importer/"' in html
    assert "csrfmiddlewaretoken" in html


@pytest.mark.django_db
def test_search_escapes_titles_from_screenscraper(client: Client, api: FakeApi) -> None:
    """A result title holding a script tag is escaped."""
    api.search["response"]["jeux"][0]["noms"] = [{"region": "eu", "text": XSS}]
    api.search["response"]["jeux"][0]["systeme"]["text"] = XSS
    _superuser(client)

    html = client.get(SEARCH_URL, {"nom": "sonic"}).content.decode()

    assert XSS not in html
    assert ESCAPED_XSS in html


@pytest.mark.django_db
def test_search_refuses_post(client: Client, api: FakeApi) -> None:
    """The search view only answers GET."""
    _superuser(client)

    assert client.post(SEARCH_URL, {"nom": "sonic"}).status_code == 405


# views: thumbnail


@pytest.mark.django_db
def test_thumbnail_serves_a_small_reencoded_cover(client: Client, api: FakeApi) -> None:
    """The thumbnail is resolved server-side, downscaled and served with safe headers."""
    api.image = _image(size=(400, 560))
    _superuser(client)

    response = client.get("/admin/screenscraper/vignette/3/1/")

    assert response.status_code == 200
    assert response["Content-Type"] == "image/webp"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert "private" in response["Cache-Control"]
    with Image.open(io.BytesIO(response.content)) as image:
        assert image.format == "WEBP"
        assert image.width <= 200
        assert image.height <= 280
    assert {r.url.host for r in api.requests} == {"api.screenscraper.fr"}


@pytest.mark.django_db
def test_thumbnail_is_cached(client: Client, api: FakeApi) -> None:
    """A second thumbnail request makes no new HTTP request."""
    _superuser(client)
    client.get("/admin/screenscraper/vignette/3/1/")
    before = len(api.requests)

    response = client.get("/admin/screenscraper/vignette/3/1/")

    assert response.status_code == 200
    assert len(api.requests) == before


@pytest.mark.django_db
def test_thumbnail_unknown_game_is_404(client: Client, api: FakeApi) -> None:
    """A game ScreenScraper does not know gives a 404."""
    api.status = 404
    _superuser(client)

    assert client.get("/admin/screenscraper/vignette/999/1/").status_code == 404


@pytest.mark.django_db
def test_thumbnail_game_without_cover_is_404(client: Client, api: FakeApi) -> None:
    """A game without a box-2D cover gives a 404."""
    api.game["response"]["jeu"]["medias"] = []
    _superuser(client)

    assert client.get("/admin/screenscraper/vignette/3/1/").status_code == 404


@pytest.mark.django_db
def test_thumbnail_with_unreadable_cover_is_404(client: Client, api: FakeApi) -> None:
    """A cover that is not a readable image gives a 404 instead of a 500."""
    api.image = b"not an image"
    _superuser(client)

    assert client.get("/admin/screenscraper/vignette/3/1/").status_code == 404


@pytest.mark.django_db
@pytest.mark.parametrize(
    "path",
    [
        "/admin/screenscraper/vignette/abc/1/",
        "/admin/screenscraper/vignette/3/abc/",
        "/admin/screenscraper/vignette/http%3A%2F%2Fevil.example.com%2Fa.png/1/",
        "/admin/screenscraper/vignette/3/",
        "/admin/screenscraper/vignette/-3/1/",
    ],
)
def test_thumbnail_takes_only_integer_ids(client: Client, api: FakeApi, path: str) -> None:
    """A non-integer id never reaches the view: 404, and nothing is requested."""
    _superuser(client)

    assert client.get(path).status_code == 404
    assert api.requests == []


@pytest.mark.django_db
def test_thumbnail_ignores_a_url_query_parameter(client: Client, api: FakeApi) -> None:
    """A ?url= parameter is never fetched: only api.screenscraper.fr is contacted."""
    _superuser(client)

    response = client.get(
        "/admin/screenscraper/vignette/3/1/", {"url": "https://evil.example.com/a.png"}
    )

    assert response.status_code == 200
    assert all("evil" not in str(request.url) for request in api.requests)


@pytest.mark.django_db
def test_thumbnail_refuses_post(client: Client, api: FakeApi) -> None:
    """The thumbnail view only answers GET."""
    _superuser(client)

    assert client.post("/admin/screenscraper/vignette/3/1/").status_code == 405


# views: import


@pytest.mark.django_db
def test_import_view_refuses_get(client: Client, api: FakeApi) -> None:
    """A GET on the import URL is refused with 405 and imports nothing."""
    _superuser(client)

    response = client.get(IMPORT_URL, {"screenscraper_id": 3, "system_id": 1})

    assert response.status_code == 405
    assert games_services.list_games().count() == 0
    assert api.requests == []


@pytest.mark.django_db
def test_import_view_needs_a_csrf_token(api: FakeApi) -> None:
    """A POST without CSRF token is refused with 403 and imports nothing."""
    client = Client(enforce_csrf_checks=True)
    _superuser(client)

    response = client.post(IMPORT_URL, {"screenscraper_id": 3, "system_id": 1})

    assert response.status_code == 403
    assert games_services.list_games().count() == 0
    assert api.requests == []


@pytest.mark.django_db
def test_import_view_with_csrf_token_imports_the_game(api: FakeApi) -> None:
    """With the CSRF token of the search page, the import goes through."""
    client = Client(enforce_csrf_checks=True)
    _superuser(client)
    token = _csrf_token(client.get(SEARCH_URL, {"nom": "sonic"}).content.decode())

    response = client.post(
        IMPORT_URL, {"screenscraper_id": 3, "system_id": 1, "csrfmiddlewaretoken": token}
    )

    assert response.status_code == 302
    assert games_services.list_games().count() == 1


@pytest.mark.django_db
def test_import_view_redirects_to_the_review_form_with_a_message(
    client: Client, api: FakeApi
) -> None:
    """After an import the admin lands on the review add form, with a French success message."""
    _superuser(client)

    response = client.post(IMPORT_URL, {"screenscraper_id": 3, "system_id": 1})

    game_id = games_services.find_game_by_screenscraper_id(screenscraper_id=3)
    assert game_id is not None
    assert response.status_code == 302
    assert response["Location"] == f"/admin/reviews/review/add/?game={game_id}"
    assert _messages(response) == [
        "Jeu importé depuis ScreenScraper. Vous pouvez maintenant rédiger la critique."
    ]


@pytest.mark.django_db
def test_import_view_followed_page_has_the_game_preselected(client: Client, api: FakeApi) -> None:
    """The review add form shows the imported game preselected and the success message."""
    _superuser(client)

    response = client.post(IMPORT_URL, {"screenscraper_id": 3, "system_id": 1}, follow=True)

    game_id = games_services.find_game_by_screenscraper_id(screenscraper_id=3)
    html = response.content.decode()
    assert response.status_code == 200
    assert f'<option value="{game_id}" selected>' in html
    assert "Jeu importé depuis ScreenScraper." in html
    _assert_no_secret(html)
    assert "screenscraper.fr" not in html


@pytest.mark.django_db
def test_import_view_without_system_id(client: Client, api: FakeApi) -> None:
    """The system id is optional in the POST."""
    _superuser(client)

    response = client.post(IMPORT_URL, {"screenscraper_id": 3})

    assert response.status_code == 302
    assert "systemeid" not in api.last("jeuInfos.php").url.params
    assert games_services.list_games().count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    "data",
    [
        {},
        {"screenscraper_id": ""},
        {"screenscraper_id": "abc"},
        {"screenscraper_id": "0"},
        {"screenscraper_id": "-3"},
        {"screenscraper_id": "3", "system_id": "abc"},
        {"screenscraper_id": "3", "system_id": "0"},
    ],
)
def test_import_view_rejects_invalid_ids(
    client: Client, api: FakeApi, data: dict[str, str]
) -> None:
    """Invalid ids redirect back to the search with a French error and import nothing."""
    _superuser(client)

    response = client.post(IMPORT_URL, data)

    assert response.status_code == 302
    assert response["Location"] == SEARCH_URL
    assert _messages(response) == ["Requête d'import invalide."]
    assert games_services.list_games().count() == 0
    assert api.requests == []


@pytest.mark.django_db
def test_import_view_api_error_redirects_with_the_french_message(
    client: Client, api: FakeApi
) -> None:
    """An API error sends the admin back to the search with its French message."""
    api.status = 431
    _superuser(client)

    response = client.post(IMPORT_URL, {"screenscraper_id": 3, "system_id": 1})

    assert response.status_code == 302
    assert response["Location"] == SEARCH_URL
    assert _messages(response) == [TooManyUnknownError.message]
    assert games_services.list_games().count() == 0


@pytest.mark.django_db
def test_import_view_invalid_game_data_redirects_with_an_error(
    client: Client, api: FakeApi
) -> None:
    """Data that fails validation (no system name) gives an error message, not a 500."""
    del api.game["response"]["jeu"]["systeme"]
    _superuser(client)

    response = client.post(IMPORT_URL, {"screenscraper_id": 3, "system_id": 1})

    assert response.status_code == 302
    assert response["Location"] == SEARCH_URL
    assert len(_messages(response)) == 1
    assert games_services.list_games().count() == 0


# views: refresh


@pytest.mark.django_db
def test_refresh_view_refuses_get(client: Client, api: FakeApi) -> None:
    """A GET on the refresh URL is refused with 405."""
    game_id = _import_sonic(api)
    _superuser(client)
    before = len(api.requests)

    response = client.get(f"/admin/screenscraper/actualiser/{game_id}/")

    assert response.status_code == 405
    assert len(api.requests) == before


@pytest.mark.django_db
def test_refresh_view_needs_a_csrf_token(api: FakeApi) -> None:
    """A refresh POST without CSRF token is refused with 403."""
    game_id = _import_sonic(api)
    client = Client(enforce_csrf_checks=True)
    _superuser(client)

    assert client.post(f"/admin/screenscraper/actualiser/{game_id}/").status_code == 403


@pytest.mark.django_db
def test_refresh_view_updates_the_game_and_returns_to_its_admin_page(
    client: Client, api: FakeApi
) -> None:
    """A refresh re-imports the game and redirects to its admin page with a French message."""
    game_id = _import_sonic(api)
    cache.clear()
    api.game["response"]["jeu"]["noms"] = [{"region": "eu", "text": "Sonic 1"}]
    _superuser(client)

    response = client.post(f"/admin/screenscraper/actualiser/{game_id}/")

    assert response.status_code == 302
    assert response["Location"] == f"/admin/games/game/{game_id}/change/"
    assert _messages(response) == ["Jeu actualisé depuis ScreenScraper."]
    assert games_services.get_game_detail(game_id).title == "Sonic 1"
    assert games_services.list_games().count() == 1


@pytest.mark.django_db
def test_refresh_view_unknown_game_is_404(client: Client, api: FakeApi) -> None:
    """Refreshing a game that does not exist gives a 404."""
    _superuser(client)

    assert client.post("/admin/screenscraper/actualiser/999999/").status_code == 404


@pytest.mark.django_db
def test_refresh_view_game_without_screenscraper_id_shows_an_error(
    client: Client, api: FakeApi
) -> None:
    """A hand-made game cannot be refreshed: back to its page with a French error."""
    game = games_services.create_game(title="Manuel", platform="PC")
    _superuser(client)

    response = client.post(f"/admin/screenscraper/actualiser/{game.pk}/")

    assert response.status_code == 302
    assert response["Location"] == f"/admin/games/game/{game.pk}/change/"
    assert _messages(response) == [
        "Ce jeu n'a pas été importé depuis ScreenScraper : rien à actualiser."
    ]
    assert api.requests == []


@pytest.mark.django_db
def test_refresh_view_api_error_keeps_the_game(client: Client, api: FakeApi) -> None:
    """An API error during a refresh shows its French message and keeps the game as it was."""
    game_id = _import_sonic(api)
    cache.clear()
    api.status = 430
    _superuser(client)

    response = client.post(f"/admin/screenscraper/actualiser/{game_id}/")

    assert response.status_code == 302
    assert _messages(response) == [QuotaExceededError.message]
    assert games_services.get_game_detail(game_id).title == "Sonic the Hedgehog"


# settings


def _load_settings(monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> ModuleType:
    """Execute config/settings.py as a fresh module under the given SCREENSCRAPER_* environment."""
    monkeypatch.setenv("SECRET_KEY", "probe-key")
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@localhost:5432/probe")
    monkeypatch.delenv("CACHE_DIR", raising=False)
    for name in (
        "SCREENSCRAPER_DEVID",
        "SCREENSCRAPER_DEVPASSWORD",
        "SCREENSCRAPER_SOFTNAME",
        "SCREENSCRAPER_SSID",
        "SCREENSCRAPER_SSPASSWORD",
    ):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    spec = importlib.util.spec_from_file_location("settings_probe", SETTINGS_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _enabled_after_loading(module: ModuleType, settings: Settings) -> bool:
    """Apply the SCREENSCRAPER_* values of a loaded settings module and ask is_enabled()."""
    for name in (
        "SCREENSCRAPER_DEVID",
        "SCREENSCRAPER_DEVPASSWORD",
        "SCREENSCRAPER_SOFTNAME",
        "SCREENSCRAPER_SSID",
        "SCREENSCRAPER_SSPASSWORD",
    ):
        setattr(settings, name, getattr(module, name))
    return catalog_services.is_enabled()


@pytest.mark.parametrize("value", [None, "", "   "])
def test_settings_load_with_screenscraper_variables_unset_or_empty(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, value: str | None
) -> None:
    """Unset, empty or blank SCREENSCRAPER_* variables load fine and disable the feature."""
    names = (
        "SCREENSCRAPER_DEVID",
        "SCREENSCRAPER_DEVPASSWORD",
        "SCREENSCRAPER_SOFTNAME",
        "SCREENSCRAPER_SSID",
        "SCREENSCRAPER_SSPASSWORD",
    )
    env = {} if value is None else dict.fromkeys(names, value)

    module = _load_settings(monkeypatch, env)

    for name in names:
        assert getattr(module, name) == ""
    assert not hasattr(module, "SCREENSCRAPER_ENABLED")
    assert _enabled_after_loading(module, settings) is False


def test_settings_read_and_strip_screenscraper_variables(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    """Filled variables are read stripped and enable the feature."""
    module = _load_settings(
        monkeypatch,
        {
            "SCREENSCRAPER_DEVID": " id ",
            "SCREENSCRAPER_DEVPASSWORD": "pw",
            "SCREENSCRAPER_SOFTNAME": "soft",
        },
    )

    assert module.SCREENSCRAPER_DEVID == "id"
    assert module.SCREENSCRAPER_SSID == ""
    assert _enabled_after_loading(module, settings) is True


def test_settings_partial_screenscraper_variables_stay_disabled(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    """Without the software name the feature stays disabled."""
    module = _load_settings(
        monkeypatch, {"SCREENSCRAPER_DEVID": "id", "SCREENSCRAPER_DEVPASSWORD": "pw"}
    )

    assert _enabled_after_loading(module, settings) is False


def test_settings_cache_dir_defaults_under_the_project_var_folder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without CACHE_DIR the file cache lives in BASE_DIR/var/cache, never in /tmp."""
    module = _load_settings(monkeypatch, {})

    cache_settings = module.CACHES["default"]
    location = Path(cache_settings["LOCATION"])
    assert cache_settings["BACKEND"] == "django.core.cache.backends.filebased.FileBasedCache"
    assert location == Path(module.BASE_DIR) / "var" / "cache"
    assert location.is_relative_to(ROOT / "var" / "cache")
    assert not location.is_relative_to(Path("/tmp"))
    assert not location.is_relative_to(Path(tempfile.gettempdir()))


def test_settings_cache_dir_variable_overrides_the_default(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """CACHE_DIR sets the file cache location, stripped."""
    module = _load_settings(monkeypatch, {"CACHE_DIR": f" {tmp_path / 'shared'} "})

    assert module.CACHES["default"]["LOCATION"] == str(tmp_path / "shared")


def test_settings_blank_cache_dir_falls_back_to_the_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A blank CACHE_DIR is the same as unset."""
    module = _load_settings(monkeypatch, {"CACHE_DIR": "   "})

    assert Path(module.CACHES["default"]["LOCATION"]) == ROOT / "var" / "cache"


def test_settings_test_uses_a_local_memory_cache(settings: Settings) -> None:
    """Tests never share cache state through files."""
    assert settings.CACHES["default"]["BACKEND"] == "django.core.cache.backends.locmem.LocMemCache"


# hardening: host check, budget, deadline, temp files


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.com\\.screenscraper.fr/a",
        "https://a_b.screenscraper.fr/a",
        "https://a b.screenscraper.fr/a",
        "https://evil.com#.screenscraper.fr/a",
        "https://sub.screenscraper.fr\\@evil.com/a",
        "https://screenscraper.fr.evil.com/a",
    ],
)
def test_download_media_host_must_be_a_plain_hostname(url: str) -> None:
    """Hosts with backslashes, spaces or underscores never pass the suffix check."""
    client, seen = _client_for(lambda request: httpx.Response(200, content=_image()))

    with pytest.raises(MediaDownloadError):
        client.download_media(url, kind="box_3d")

    assert seen == []
    assert _leftovers() == []


def test_byte_budget_spends_then_refuses() -> None:
    """A budget accepts bytes up to its total and refuses the next one."""
    budget = ByteBudget(100)

    budget.consume(60)
    budget.consume(40)

    assert budget.remaining == 0
    with pytest.raises(MediaDownloadError, match="volume total"):
        budget.consume(1)
    assert ByteBudget().remaining == client_module.IMPORT_MAX_BYTES == 150 * 1024 * 1024


def test_download_media_budget_is_shared_between_downloads() -> None:
    """Once the shared budget is spent, the next download is refused and leaves no file."""
    client, _ = _client_for(lambda request: httpx.Response(200, content=FAKE_PDF))
    budget = ByteBudget(len(FAKE_PDF) + 5)
    url = "https://api.screenscraper.fr/a"

    first = client.download_media(url, kind="manual", budget=budget)
    with pytest.raises(MediaDownloadError, match="volume total"):
        client.download_media(url, kind="manual", budget=budget)

    assert _leftovers() == [first.path.name]


@pytest.mark.django_db
def test_import_game_is_cancelled_once_the_import_byte_budget_is_spent(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """When the byte budget runs out, the import is cancelled and nothing is saved."""
    monkeypatch.setattr(catalog_services, "ByteBudget", lambda: ByteBudget(len(_image()) + 5))
    caplog.set_level(logging.DEBUG)
    before = _stored()

    with pytest.raises(IncompleteImportError) as raised:
        _import_sonic(api)

    assert "volume total dépassé" in raised.value.message
    assert "jaquette" not in raised.value.message
    assert "volume total" in caplog.text
    _assert_no_secret(caplog.text)
    _assert_nothing_imported(before)


@pytest.mark.parametrize(
    ("kind", "elapsed", "accepted"),
    [
        ("wheel", 29.0, True),
        ("wheel", 31.0, False),
        ("video", 31.0, True),
        ("video", 119.0, True),
        ("video", 121.0, False),
        ("manual", 31.0, True),
        ("manual", 121.0, False),
    ],
)
def test_download_media_deadline_depends_on_the_kind(
    monkeypatch: pytest.MonkeyPatch, kind: str, elapsed: float, accepted: bool
) -> None:
    """Images get 30 seconds, video and manuals 120; a slower download is cut."""
    body = {"wheel": _image(), "video": FAKE_MP4, "manual": FAKE_PDF}[kind]
    ticks = itertools.chain([0.0], itertools.repeat(elapsed))
    fake_time = SimpleNamespace(monotonic=lambda: next(ticks), time=time.time, sleep=time.sleep)
    monkeypatch.setattr(client_module, "time", fake_time)
    client, _ = _client_for(lambda request: httpx.Response(200, content=body))

    if accepted:
        media = client.download_media("https://api.screenscraper.fr/a", kind=kind)
        assert media.path.exists()
    else:
        with pytest.raises(MediaDownloadError, match="trop lent"):
            client.download_media("https://api.screenscraper.fr/a", kind=kind)
        assert _leftovers() == []


def test_deadline_constants() -> None:
    """The documented deadlines are 30 seconds for images and 120 for video and PDF."""
    assert client_module.IMAGE_DEADLINE == 30.0
    assert client_module.LONG_DEADLINE == 120.0


@pytest.mark.parametrize(
    ("kind", "status", "body"),
    [
        ("box_3d", 200, b"not an image"),
        ("video", 200, b"junk"),
        ("manual", 200, b"junk"),
        ("wheel", 404, b""),
        ("wheel", 200, b"x" * 2048),
    ],
)
def test_download_media_refusal_leaves_no_temp_file(
    monkeypatch: pytest.MonkeyPatch, kind: str, status: int, body: bytes
) -> None:
    """Whatever the reason of a refusal, no temp file stays in the directory."""
    monkeypatch.setattr(client_module, "IMAGE_MAX_BYTES", 1024)
    client, _ = _client_for(lambda request: httpx.Response(status, content=body))

    with pytest.raises(MediaDownloadError):
        client.download_media("https://api.screenscraper.fr/a", kind=kind)

    assert _leftovers() == []


def test_download_media_oversized_dimensions_leave_no_temp_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An image refused for its dimensions leaves neither the raw nor a re-encoded file."""
    monkeypatch.setattr(client_module, "MAX_IMAGE_PIXELS", 10)
    client, _ = _client_for(lambda request: httpx.Response(200, content=_image()))

    with pytest.raises(MediaDownloadError):
        client.download_media("https://api.screenscraper.fr/a", kind="fanart")

    assert _leftovers() == []


@pytest.mark.parametrize("error", [httpx.InvalidURL, httpx.StreamError])
def test_download_media_httpx_url_and_stream_errors_are_media_errors(
    error: Callable[[str], Exception], caplog: pytest.LogCaptureFixture
) -> None:
    """InvalidURL and StreamError (with the URL in their text) leak nothing and clean up."""

    def handler(request: httpx.Request) -> httpx.Response:
        """Fail with the credentials-bearing URL in the message."""
        raise error(f"boom {request.url}")

    client, _ = _client_for(handler)
    caplog.set_level(logging.DEBUG)

    with pytest.raises(MediaDownloadError) as raised:
        client.download_media(SECRET_MEDIA_URL, kind="box_2d")

    assert raised.value.message == MediaDownloadError.message
    _assert_no_secret(str(raised.value))
    _assert_no_secret(caplog.text)
    assert raised.value.__cause__ is None
    assert raised.value.__suppress_context__
    assert _leftovers() == []


def test_download_media_stream_error_in_the_middle_of_a_body() -> None:
    """A stream that breaks after the first chunk is a media error and leaves no file."""

    def body() -> Iterator[bytes]:
        """Yield a chunk, then fail like a closed stream."""
        yield b"x" * 10
        raise httpx.StreamError(f"broken {SECRET_MEDIA_URL}")

    client, _ = _client_for(lambda request: httpx.Response(200, content=body()))

    with pytest.raises(MediaDownloadError) as raised:
        client.download_media("https://api.screenscraper.fr/a", kind="wheel")

    _assert_no_secret(str(raised.value))
    assert _leftovers() == []


@pytest.mark.parametrize("error", [httpx.InvalidURL, httpx.StreamError])
def test_api_call_httpx_url_and_stream_errors_are_unavailable(
    error: Callable[[str], Exception], caplog: pytest.LogCaptureFixture
) -> None:
    """InvalidURL and StreamError on an API call give UnavailableError without any password."""

    def handler(request: httpx.Request) -> httpx.Response:
        """Fail with the credentials-bearing URL in the message."""
        raise error(f"boom {request.url}")

    client, _ = _client_for(handler)
    caplog.set_level(logging.DEBUG)

    with pytest.raises(UnavailableError) as raised:
        client.get_game(game_id=3)

    _assert_no_secret(str(raised.value))
    _assert_no_secret(caplog.text)
    assert raised.value.__suppress_context__


@pytest.fixture
def system_tmp(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Make tempfile create its directories under a known folder."""
    path = tmp_path / "systmp"
    path.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(path))
    return path


@pytest.mark.django_db
def test_import_game_leaves_no_temp_directory(
    api: FakeApi, system_tmp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After a successful import, the temporary download directory is gone."""
    used: list[Path] = []
    original = games_services.save_game_metadata

    def spy(
        *, metadata: games_services.GameMetadata, media: list[MediaFile]
    ) -> games_services.SavedGame:
        """Record where the media files were while saving."""
        used.extend(item.path.parent for item in media)
        return original(metadata=metadata, media=media)

    monkeypatch.setattr(games_services, "save_game_metadata", spy)

    _import_sonic(api)

    assert used
    assert all(parent.parent == system_tmp for parent in used)
    assert list(system_tmp.iterdir()) == []


@pytest.mark.django_db
def test_import_game_leaves_no_temp_directory_after_a_failure(
    api: FakeApi, system_tmp: Path
) -> None:
    """When saving fails (validation error), the temporary directory is still removed."""
    del api.game["response"]["jeu"]["systeme"]

    with pytest.raises(ValidationError):
        _import_sonic(api)

    assert list(system_tmp.iterdir()) == []


@pytest.mark.django_db
def test_import_game_with_failing_media_leaves_no_temp_directory(
    api: FakeApi, system_tmp: Path
) -> None:
    """A cancelled import for missing media leaves no partial file behind."""
    api.failing = {"mediaJeu.php"}
    api.junk = {"mediaVideoJeu.php"}

    with pytest.raises(IncompleteImportError):
        _import_sonic(api)

    assert list(system_tmp.iterdir()) == []


@pytest.mark.django_db
def test_thumbnail_view_leaves_no_temp_file(client: Client, api: FakeApi, system_tmp: Path) -> None:
    """Serving a thumbnail cleans up its temporary files."""
    _superuser(client)

    assert client.get("/admin/screenscraper/vignette/3/1/").status_code == 200

    assert list(system_tmp.iterdir()) == []


def _staff_with(client: Client, *codenames: str) -> User:
    """Log in a staff user holding only the given game permissions."""
    user = User.objects.create_user("limited", password="pw", is_staff=True)
    user.user_permissions.set(Permission.objects.filter(codename__in=codenames))
    login_verified(client, user)
    return user


@pytest.mark.django_db
def test_import_view_reimport_without_change_permission_is_403(
    client: Client, api: FakeApi
) -> None:
    """A user who can only add games gets a French 403 when the game already exists."""
    game_id = _import_sonic(api)
    before = games_services.get_game_detail(game_id)
    requests_before = api.count("jeuInfos.php")
    _staff_with(client, "add_game")

    response = client.post(IMPORT_URL, {"screenscraper_id": 3, "system_id": 1})

    assert response.status_code == 403
    assert "Ce jeu existe déjà" in response.content.decode()
    assert api.count("jeuInfos.php") == requests_before
    assert games_services.get_game_detail(game_id) == before


@pytest.mark.django_db
def test_import_view_new_game_needs_only_the_add_permission(client: Client, api: FakeApi) -> None:
    """A user who can add games imports a new game."""
    _staff_with(client, "add_game")

    response = client.post(IMPORT_URL, {"screenscraper_id": 3, "system_id": 1})

    assert response.status_code == 302
    assert games_services.find_game_by_screenscraper_id(screenscraper_id=3) is not None


@pytest.mark.django_db
def test_import_view_reimport_with_change_permission_updates_the_game(
    client: Client, api: FakeApi
) -> None:
    """A user who can add and change games re-imports an existing game in place."""
    game_id = _import_sonic(api)
    _staff_with(client, "add_game", "change_game")

    response = client.post(IMPORT_URL, {"screenscraper_id": 3, "system_id": 1})

    assert response.status_code == 302
    assert games_services.list_games().count() == 1
    assert games_services.find_game_by_screenscraper_id(screenscraper_id=3) == game_id


# hardening: settings_test


def _load_settings_test(
    monkeypatch: pytest.MonkeyPatch, *, exported: str | None, test_url: str | None
) -> ModuleType:
    """Execute config/settings_test.py as a fresh module under the given environment."""
    monkeypatch.setenv("DATABASE_URL", exported or "postgres://placeholder/db")
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    if test_url is not None:
        monkeypatch.setenv("TEST_DATABASE_URL", test_url)
    spec = importlib.util.spec_from_file_location("settings_test_probe", SETTINGS_TEST_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_settings_test_ignores_an_exported_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    """An exported DATABASE_URL (even on 5432) is replaced by the test-only default."""
    _load_settings_test(
        monkeypatch, exported="postgres://undervolt:secret@localhost:5432/prod", test_url=None
    )

    assert os.environ["DATABASE_URL"] == "postgres://undervolt:undervolt@localhost:5433/undervolt"


def test_settings_test_uses_test_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    """TEST_DATABASE_URL overrides the default database."""
    url = "postgres://undervolt:pw@localhost:5434/other"

    _load_settings_test(monkeypatch, exported=None, test_url=url)

    assert os.environ["DATABASE_URL"] == url


@pytest.mark.parametrize(
    "url",
    [
        "postgres://undervolt:undervolt@localhost:5432/undervolt",
        "postgres://postgres:pw@localhost:5433/undervolt",
        "postgres://localhost:5433/undervolt",
        "postgres://undervolt:pw@localhost/undervolt",
    ],
    ids=["port-5432", "other-user", "no-user", "no-port-means-5432"],
)
def test_settings_test_refuses_unsafe_database_urls(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    """Port 5432, any user but undervolt, and a URL with no port are refused."""
    with pytest.raises(ImproperlyConfigured):
        _load_settings_test(monkeypatch, exported=None, test_url=url)


# search service and view


def _many_results(count: int) -> dict[str, Any]:
    """Return a search payload of `count` games; the last one has no cover."""
    jeux: list[dict[str, Any]] = []
    for index in range(count):
        entry: dict[str, Any] = {
            "id": str(100 + index),
            "noms": [{"region": "eu", "text": f"Jeu {index}"}],
            "systeme": {"id": "1", "text": "Megadrive"},
            "medias": [
                {
                    "type": "box-2D",
                    "region": "eu",
                    "format": "png",
                    "url": SECRET_MEDIA_URL.replace("jeuid=3", f"jeuid={100 + index}"),
                }
            ],
        }
        if index == count - 1:
            entry["medias"] = []
        jeux.append(entry)
    return {"response": {"jeux": jeux}}


@pytest.mark.django_db
def test_search_service_makes_one_local_lookup(
    api: FakeApi, django_assert_num_queries: DjangoAssertNumQueries
) -> None:
    """Searching 12 games costs a single database query and flags the imported one."""
    api.search = _many_results(12)
    imported = games_services.save_game_metadata(
        metadata=games_services.GameMetadata(
            screenscraper_id=100,
            screenscraper_system_id=1,
            title="Jeu 0",
            platform="Megadrive",
            release_date=None,
            publisher="",
            developer="",
            players="",
            synopsis="",
            community_rating=None,
        ),
        media=[],
    )

    with django_assert_num_queries(1):
        page = catalog_services.search(name="jeu", system_id=None, client=api.client())

    assert page.searched is True
    assert len(page.rows) == 12
    assert page.rows[0].existing_id == imported.game_id
    assert all(row.existing_id is None for row in page.rows[1:])


@pytest.mark.django_db
def test_search_service_without_a_name_does_not_search(api: FakeApi) -> None:
    """Without a name only the systems are listed: no search and no database query."""
    page = catalog_services.search(name=None, system_id=None, client=api.client())

    assert page.searched is False
    assert page.rows == []
    assert [system.name for system in page.systems] == ["Master System", "Megadrive"]
    assert api.count("jeuRecherche.php") == 0


@pytest.mark.django_db
def test_search_service_thumbnails_for_the_first_ten_rows_only(api: FakeApi) -> None:
    """has_thumbnail is true for at most 10 rows, and never for a row without cover."""
    api.search = _many_results(12)

    page = catalog_services.search(name="jeu", system_id=None, client=api.client())

    assert [row.has_thumbnail for row in page.rows] == [True] * 10 + [False, False]


@pytest.mark.django_db
def test_search_page_renders_at_most_ten_thumbnails(client: Client, api: FakeApi) -> None:
    """The page prints an <img> for the first 10 rows only, all 12 rows still listed."""
    api.search = _many_results(12)
    _superuser(client)

    html = client.get(SEARCH_URL, {"nom": "jeu"}).content.decode()

    assert html.count('<img src="/admin/screenscraper/vignette/') == 10
    assert html.count("Jeu ") >= 12
    assert 'loading="lazy"' in html
    assert "screenscraper.fr" not in html


# import: deadline, fallback, atomicity, refresh


def _stored() -> set[str]:
    """Return the names of every file stored under games/ and games/media/."""
    names: set[str] = set()
    for folder in ("games", "games/media"):
        try:
            names.update(f"{folder}/{name}" for name in default_storage.listdir(folder)[1])
        except FileNotFoundError:
            continue
    return names


def test_byte_budget_seconds_left_follows_the_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """The import deadline counts down with the clock and never goes below zero."""
    now = [100.0]
    fake_time = SimpleNamespace(monotonic=lambda: now[0], time=time.time, sleep=time.sleep)
    monkeypatch.setattr(client_module, "time", fake_time)

    budget = ByteBudget(seconds=150.0)
    assert budget.seconds_left() == 150.0
    now[0] = 190.0
    assert budget.seconds_left() == 60.0
    now[0] = 1000.0
    assert budget.seconds_left() == 0.0
    assert client_module.IMPORT_DEADLINE == 150.0


def test_download_media_refuses_when_the_import_deadline_has_passed() -> None:
    """With no time left in the import budget, no request is sent and no file is left."""
    client, seen = _client_for(lambda request: httpx.Response(200, content=_image()))

    with pytest.raises(MediaDownloadError, match="délai total"):
        client.download_media(
            "https://api.screenscraper.fr/a", kind="wheel", budget=ByteBudget(seconds=0)
        )

    assert seen == []
    assert _leftovers() == []


@pytest.mark.django_db
def test_import_game_is_cancelled_at_the_import_deadline(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Once the import deadline passes, the import is cancelled: every missing media is listed."""
    now = [0.0]
    fake_time = SimpleNamespace(monotonic=lambda: now[0], time=time.time, sleep=time.sleep)
    monkeypatch.setattr(client_module, "time", fake_time)

    def handler(request: httpx.Request) -> httpx.Response:
        """Serve like the fake API, but let the clock jump while the first media downloads."""
        if request.url.path == "/api2/mediaJeu.php":
            now[0] = 1000.0
        return api(request)

    client = _Client(transport=httpx.MockTransport(handler), sleep=lambda _: None)
    caplog.set_level(logging.DEBUG)
    before = _stored()

    with pytest.raises(IncompleteImportError) as raised:
        catalog_services.import_game(screenscraper_id=3, system_id=1, client=client)

    for label in ("jaquette", "logo", "vidéo", "manuel"):
        assert f"{label} (délai dépassé)" in raised.value.message
    assert api.count("mediaJeu.php") == 1
    assert api.count("mediaVideoJeu.php") == 0
    assert "Import deadline reached" in caplog.text
    _assert_no_secret(caplog.text)
    _assert_nothing_imported(before)


@pytest.mark.django_db
@pytest.mark.parametrize(("mode", "expected_requests"), [("failing", 4), ("junk", 2)])
def test_import_game_falls_back_to_the_plain_video(
    api: FakeApi, mode: str, expected_requests: int
) -> None:
    """A failed (retried) or non-MP4 video-normalized falls back to the plain video."""
    if mode == "failing":
        api.failing = {"media=video-normalized"}
    else:
        api.junk = {"media=video-normalized"}

    game_id = _import_sonic(api)

    assert len(games_services.get_game_detail(game_id).media["video"]) == 1
    video_urls = [str(r.url) for r in api.requests if r.url.path == "/api2/mediaVideoJeu.php"]
    assert len(video_urls) == expected_requests
    assert "media=video-normalized" in video_urls[0]
    assert "media=video&" in video_urls[-1]


@pytest.mark.django_db
def test_import_game_is_cancelled_without_any_working_video(api: FakeApi) -> None:
    """If both video URLs fail (3 tries each), the import is cancelled and names the video."""
    api.failing = {"mediaVideoJeu.php"}
    before = _stored()

    with pytest.raises(IncompleteImportError) as raised:
        _import_sonic(api)

    assert "vidéo (indisponible (HTTP 500))" in raised.value.message
    assert api.count("mediaVideoJeu.php") == 6
    _assert_nothing_imported(before)


@pytest.mark.django_db
def test_import_game_genre_failure_rolls_back_the_whole_import(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If linking the genres fails, no game and no tag is left."""

    def boom(*, game_id: int, names: list[str], english_names: object = None) -> None:
        """Fail like a broken tags module."""
        raise RuntimeError("genres down")

    monkeypatch.setattr(tags_services, "set_game_genres", boom)

    with pytest.raises(RuntimeError, match="genres down"):
        _import_sonic(api)

    assert games_services.list_games().count() == 0
    assert tags_services.list_tags() == []


@pytest.mark.django_db
def test_import_game_stores_the_english_synopsis_and_genre_names(api: FakeApi) -> None:
    """An import stores the English synopsis and the English names of the new genres."""
    game_id = _import_sonic(api)

    detail = games_services.get_game_detail(game_id)
    assert detail.synopsis == "Le Dr Robotnik a volé les Émeraudes du Chaos."
    assert detail.synopsis_en == "Dr. Robotnik has stolen the Chaos Emeralds."
    with translation.override("en"):
        english = [tag.name for tag in tags_services.tags_for_games([game_id])[game_id]]
    with translation.override("fr"):
        french = [tag.name for tag in tags_services.tags_for_games([game_id])[game_id]]
    assert english == ["Action", "Platform"]
    assert french == ["Action", "Plateforme"]


@pytest.mark.django_db
def test_import_game_without_english_texts_stores_empty_ones(api: FakeApi) -> None:
    """Without English synopsis or genre names, the import stores none (French fallback)."""
    jeu = api.game["response"]["jeu"]
    jeu["synopsis"] = [{"langue": "fr", "text": "Seulement en français."}]
    jeu["genres"] = [{"noms": [{"langue": "fr", "text": "Plateforme"}]}]

    game_id = _import_sonic(api)

    assert games_services.get_game_detail(game_id).synopsis_en == ""
    with translation.override("en"):
        assert [tag.name for tag in tags_services.list_tags()] == ["Plateforme"]


@pytest.mark.django_db
def test_reimport_english_synopsis_kept_when_absent_replaced_when_present(api: FakeApi) -> None:
    """A refresh without English keeps the stored English synopsis; a new one replaces it."""
    game_id = _import_sonic(api)
    synopsis = api.game["response"]["jeu"]["synopsis"]

    cache.clear()
    synopsis[:] = [{"langue": "fr", "text": "Synopsis mis à jour."}]
    assert _import_sonic(api) == game_id
    detail = games_services.get_game_detail(game_id)
    assert detail.synopsis == "Synopsis mis à jour."
    assert detail.synopsis_en == "Dr. Robotnik has stolen the Chaos Emeralds."

    cache.clear()
    synopsis.append({"langue": "en", "text": "Updated synopsis."})
    assert _import_sonic(api) == game_id
    assert games_services.get_game_detail(game_id).synopsis_en == "Updated synopsis."


@pytest.mark.django_db
def test_reimport_keeps_an_english_genre_name_already_set(api: FakeApi) -> None:
    """A refresh with another English genre name never overwrites the stored one."""
    game_id = _import_sonic(api)
    cache.clear()
    api.game["response"]["jeu"]["genres"][0]["noms"][0]["text"] = "Platformer"

    assert _import_sonic(api) == game_id

    with translation.override("en"):
        assert [tag.name for tag in tags_services.list_tags()] == ["Action", "Platform"]


def _stored_names() -> set[str]:
    """List every file name stored under games/ and games/media/."""
    names: set[str] = set()
    for folder in ("games", "games/media"):
        if default_storage.exists(folder):
            names.update(f"{folder}/{name}" for name in default_storage.listdir(folder)[1])
    return names


def _spy_delete_stored_files(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Record the names each delete_stored_files call receives, still deleting them."""
    calls: list[list[str]] = []
    original = games_services.delete_stored_files

    def spy(*, names: Iterable[str]) -> None:
        """Record the names, then delete them."""
        listed = list(names)
        calls.append(listed)
        original(names=listed)

    monkeypatch.setattr(games_services, "delete_stored_files", spy)
    return calls


@pytest.mark.django_db
def test_import_game_genre_failure_deletes_the_new_files(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A genre failure after the save deletes exactly the files just written."""
    saved_results: list[games_services.SavedGame] = []
    original_save = games_services.save_game_metadata

    def spy_save(
        *, metadata: games_services.GameMetadata, media: list[MediaFile]
    ) -> games_services.SavedGame:
        """Keep the SavedGame the catalog receives."""
        saved = original_save(metadata=metadata, media=media)
        saved_results.append(saved)
        return saved

    def boom(*, game_id: int, names: list[str], english_names: object = None) -> None:
        """Fail like a broken tags module."""
        raise RuntimeError("genres down")

    monkeypatch.setattr(games_services, "save_game_metadata", spy_save)
    monkeypatch.setattr(tags_services, "set_game_genres", boom)
    calls = _spy_delete_stored_files(monkeypatch)
    before = _stored_names()

    with pytest.raises(RuntimeError, match="genres down"):
        _import_sonic(api)

    assert len(saved_results) == 1
    assert saved_results[0].new_files
    assert calls == [list(saved_results[0].new_files)]
    assert _stored_names() == before


@pytest.mark.django_db
def test_import_game_save_failure_does_not_call_delete_stored_files(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When save_game_metadata itself fails, the catalog has no SavedGame and deletes nothing."""

    def boom(*, metadata: games_services.GameMetadata, media: list[MediaFile]) -> Any:
        """Fail like a broken games module."""
        raise RuntimeError("save down")

    monkeypatch.setattr(games_services, "save_game_metadata", boom)
    calls = _spy_delete_stored_files(monkeypatch)
    before = _stored_names()

    with pytest.raises(RuntimeError, match="save down"):
        _import_sonic(api)

    assert calls == []
    assert _stored_names() == before


@pytest.mark.django_db
def test_import_game_success_deletes_nothing(api: FakeApi, monkeypatch: pytest.MonkeyPatch) -> None:
    """A successful import never calls delete_stored_files and keeps its files."""
    calls = _spy_delete_stored_files(monkeypatch)
    before = _stored_names()

    game_id = _import_sonic(api)

    assert calls == []
    detail = games_services.get_game_detail(game_id)
    stored = _stored_names()
    assert stored > before
    assert all(
        url.removeprefix("/media/") in stored for urls in detail.media.values() for url in urls
    )


@pytest.mark.django_db
def test_import_game_reimport_survives_a_failing_old_file_deletion(
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
) -> None:
    """A storage error while deleting replaced files does not fail a re-import."""
    first = _import_sonic(api)
    before = games_services.get_game_detail(first)
    old_names = {url.removeprefix("/media/") for urls in before.media.values() for url in urls}
    cache.clear()
    original_delete = default_storage.delete

    def flaky_delete(name: str) -> None:
        """Fail for the replaced files only."""
        if name in old_names:
            raise OSError(f"disk error on {name}")
        original_delete(name)

    monkeypatch.setattr(default_storage, "delete", flaky_delete)
    caplog.set_level(logging.WARNING)

    with django_capture_on_commit_callbacks(execute=True):
        second = _import_sonic(api)

    after = games_services.get_game_detail(second)
    assert second == first
    new_urls = {url for urls in after.media.values() for url in urls}
    assert new_urls
    assert all(default_storage.exists(url.removeprefix("/media/")) for url in new_urls)
    assert not new_urls & {url for urls in before.media.values() for url in urls}
    assert "Could not delete stored file" in caplog.text
    assert "http" not in caplog.text
    _assert_no_secret(caplog.text)


@pytest.mark.django_db
def test_import_game_failed_reimport_keeps_the_old_game_and_files(
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
    django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
) -> None:
    """A re-import that fails after saving changes nothing: same data, old files still stored."""
    first = _import_sonic(api)
    before = games_services.get_game_detail(first)
    cache.clear()
    api.game["response"]["jeu"]["noms"] = [{"region": "eu", "text": "Changé"}]

    def boom(*, game_id: int, names: list[str], english_names: object = None) -> None:
        """Fail like a broken tags module."""
        raise RuntimeError("genres down")

    monkeypatch.setattr(tags_services, "set_game_genres", boom)

    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        with pytest.raises(RuntimeError):
            _import_sonic(api)

    assert callbacks == []
    assert games_services.get_game_detail(first) == before
    assert all(
        default_storage.exists(url.removeprefix("/media/"))
        for urls in before.media.values()
        for url in urls
    )


@pytest.mark.django_db
def test_import_game_failed_import_leaves_no_stored_file(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A first import that fails after saving leaves no orphan file in storage."""
    before = _stored()

    def boom(*, game_id: int, names: list[str], english_names: object = None) -> None:
        """Fail like a broken tags module."""
        raise RuntimeError("genres down")

    monkeypatch.setattr(tags_services, "set_game_genres", boom)

    with pytest.raises(RuntimeError):
        _import_sonic(api)

    assert _stored() == before


@pytest.mark.django_db
def test_refresh_game_bypasses_the_cache(api: FakeApi) -> None:
    """A refresh asks ScreenScraper again even with a cached game, and rewrites the cache."""
    game_id = _import_sonic(api)
    requests_before = api.count("jeuInfos.php")
    api.game["response"]["jeu"]["noms"] = [{"region": "eu", "text": "Sonic 1"}]
    client = api.client()

    catalog_services.refresh_game(game_id=game_id, client=client)

    assert api.count("jeuInfos.php") == requests_before + 1
    assert games_services.get_game_detail(game_id).title == "Sonic 1"
    assert client.get_game(game_id=3, system_id=1).title == "Sonic 1"
    assert api.count("jeuInfos.php") == requests_before + 1


@pytest.mark.django_db
def test_get_game_fresh_reads_the_network_and_import_uses_the_cache_by_default(
    api: FakeApi,
) -> None:
    """get_game(fresh=True) skips the cached entry; a plain call reuses it."""
    client = api.client()
    client.get_game(game_id=3, system_id=1)
    client.get_game(game_id=3, system_id=1)
    assert api.count("jeuInfos.php") == 1

    client.get_game(game_id=3, system_id=1, fresh=True)

    assert api.count("jeuInfos.php") == 2


@pytest.mark.parametrize("raw", [True, False])
def test_normalize_rating_rejects_booleans(raw: bool) -> None:
    """A JSON boolean is not a rating."""
    assert parsing.normalize_rating(raw) is None


# unconfigured client


@pytest.mark.django_db
def test_import_and_download_need_the_configuration(api: FakeApi, settings: Settings) -> None:
    """With empty settings, import_game and download_media raise NotConfiguredError."""
    settings.SCREENSCRAPER_DEVPASSWORD = ""

    with pytest.raises(NotConfiguredError):
        catalog_services.import_game(screenscraper_id=3, system_id=1, client=api.client())
    with pytest.raises(NotConfiguredError):
        api.client().download_media("https://api.screenscraper.fr/a", kind="box_3d")

    assert api.requests == []
    assert _leftovers() == []
    assert games_services.list_games().count() == 0


# credentials


def test_strip_credentials_removes_every_credential_in_any_case() -> None:
    """The five credential parameters go away whatever their case; other parameters stay."""
    url = (
        "https://api.screenscraper.fr/api2/mediaJeu.php"
        "?DevId=1&DEVPASSWORD=2&SSID=3&sspassword=4&SoftName=5&jeuid=9&media=ss1&empty="
    )

    cleaned = parsing.strip_credentials(url)

    assert cleaned == "https://api.screenscraper.fr/api2/mediaJeu.php?jeuid=9&media=ss1&empty="
    assert not parsing.has_credentials(cleaned)


@pytest.mark.parametrize(
    "url", ["https://api.screenscraper.fr/a", "https://api.screenscraper.fr/a#top", ""]
)
def test_strip_credentials_leaves_a_url_without_query_unchanged(url: str) -> None:
    """A URL with no query string is returned as is."""
    assert parsing.strip_credentials(url) == url


def test_strip_credentials_keeps_a_url_with_only_other_parameters() -> None:
    """A URL whose parameters are not credentials keeps them all."""
    url = "https://api.screenscraper.fr/a?jeuid=9&media=box-2D"

    assert parsing.strip_credentials(url) == url


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://x/a?devid=1", True),
        ("https://x/a?a=1&DevPassword=2", True),
        ("https://x/a?SSID=", True),
        ("https://x/a?softname=x&b=2", True),
        ("https://x/a?jeuid=9&media=ss1", False),
        ("https://x/a", False),
        ("https://x/a?notdevid=1", False),
    ],
)
def test_has_credentials(url: str, expected: bool) -> None:
    """has_credentials spots a credential parameter, case-insensitively."""
    assert parsing.has_credentials(url) is expected


def test_check_no_secret_raises_without_echoing_the_value() -> None:
    """A URL still carrying a credential is refused with a message that hides the value."""
    with pytest.raises(RuntimeError) as raised:
        client_module._check_no_secret(
            "https://x/a?media=1", f"https://x/a?devpassword={DEV_PASSWORD}"
        )

    assert DEV_PASSWORD not in str(raised.value)
    assert "devpassword" not in str(raised.value).lower()
    client_module._check_no_secret("https://x/a?media=1", None, "")


def test_sample_payload_urls_come_out_without_credentials() -> None:
    """Every media URL of the sample (even the ones that carried devid/devpassword) is clean."""
    info = parsing.parse_game(SAMPLE)

    assert info is not None
    urls = [m.url for m in info.medias] + [m.fallback_url for m in info.medias if m.fallback_url]
    assert urls
    for url in urls:
        assert not parsing.has_credentials(url)
        assert "devpassword" not in url.lower()
        assert "devid" not in url.lower()


def test_client_caches_hold_no_credentials(api: FakeApi) -> None:
    """The cached game, search results and cover entries never contain a credential."""
    client = api.client()
    client.search_games(name="sonic", system_id=None)
    client.get_game(game_id=3, system_id=1)

    info = cache.get(client_module.CACHE_KEY_GAME.format(game_id=3, system_id=1))
    digest = hashlib.sha256(b"sonic|0").hexdigest()
    results = cache.get(client_module.CACHE_KEY_SEARCH.format(digest=digest))
    cover = cache.get(client_module.CACHE_KEY_COVER.format(game_id=3))

    assert info is not None
    assert results
    assert cover
    for media in info.medias:
        assert not parsing.has_credentials(media.url)
        assert media.fallback_url is None or not parsing.has_credentials(media.fallback_url)
    assert all(not parsing.has_credentials(r.cover_url or "") for r in results)
    assert not parsing.has_credentials(cover)
    assert [client.search_games(name="sonic", system_id=None)[0].cover_url] == [
        results[0].cover_url
    ]


def test_allowed_host_receives_all_five_credentials() -> None:
    """A media request to screenscraper.fr carries the five credentials and its own parameters."""
    client, seen = _client_for(lambda request: httpx.Response(200, content=_image()))

    client.download_media("https://api.screenscraper.fr/a?media=ss1", kind="screenshot")

    params = seen[0].url.params
    assert params["devid"] == DEV_ID
    assert params["devpassword"] == DEV_PASSWORD
    assert params["softname"] == "undervolt-test"
    assert params["ssid"] == USER_ID
    assert params["sspassword"] == USER_PASSWORD
    assert params["media"] == "ss1"
    assert "output" not in params


def test_redirect_to_another_screenscraper_host_gets_credentials_again() -> None:
    """Each hop to a screenscraper.fr host sends our credentials, not the ones in Location."""

    def handler(request: httpx.Request) -> httpx.Response:
        """Redirect once, with an attacker-chosen credential in Location."""
        if request.url.host == "api.screenscraper.fr":
            location = "https://www.screenscraper.fr/b?devpassword=attacker&k=v"
            return httpx.Response(302, headers={"location": location})
        return httpx.Response(200, content=_image())

    client, seen = _client_for(handler)

    client.download_media("https://api.screenscraper.fr/a", kind="wheel")

    assert [r.url.host for r in seen] == ["api.screenscraper.fr", "www.screenscraper.fr"]
    assert seen[1].url.params.get_list("devpassword") == [DEV_PASSWORD]
    assert seen[1].url.params["sspassword"] == USER_PASSWORD
    assert seen[1].url.params["k"] == "v"


def test_redirect_to_a_foreign_host_sends_no_request_and_no_credentials() -> None:
    """A redirect outside screenscraper.fr is never requested, so nothing leaks to it."""

    def handler(request: httpx.Request) -> httpx.Response:
        """Redirect to a foreign host."""
        return httpx.Response(302, headers={"location": "https://evil.example.com/steal"})

    client, seen = _client_for(handler)

    with pytest.raises(MediaDownloadError):
        client.download_media("https://api.screenscraper.fr/a", kind="wheel")

    assert {r.url.host for r in seen} == {"api.screenscraper.fr"}
    assert all("evil" not in str(r.url) for r in seen)


@pytest.mark.parametrize(
    "url", ["https://evil.example.com/a.png", "http://api.screenscraper.fr/a.png"]
)
def test_refused_host_sends_no_request_at_all(url: str) -> None:
    """A refused URL produces no request, so credentials cannot reach it."""
    client, seen = _client_for(lambda request: httpx.Response(200, content=_image()))

    with pytest.raises(MediaDownloadError):
        client.download_media(url, kind="wheel")

    assert seen == []


@pytest.mark.django_db
def test_import_with_failures_logs_no_secret(
    api: FakeApi, caplog: pytest.LogCaptureFixture
) -> None:
    """Failing and refused media are logged without any credential or query string."""
    api.failing = {"media=ss2", "mediaManuelJeu.php"}
    api.junk = {"media=fanart"}
    caplog.set_level(logging.DEBUG)

    with pytest.raises(IncompleteImportError) as raised:
        _import_sonic(api)

    assert "Media attempt 3/3 failed" in caplog.text
    _assert_no_secret(caplog.text)
    _assert_no_secret(raised.value.message)
    assert DEV_ID not in caplog.text
    assert DEV_ID not in raised.value.message
    assert USER_ID not in caplog.text
    assert "devpassword" not in caplog.text.lower()


@pytest.mark.django_db
def test_thumbnail_download_carries_the_credentials(client: Client, api: FakeApi) -> None:
    """The server-side cover fetch for a thumbnail is authenticated, the browser URL is not."""
    _superuser(client)

    response = client.get("/admin/screenscraper/vignette/3/1/")

    assert response.status_code == 200
    cover_request = api.last("mediaJeu.php")
    assert cover_request.url.params["devpassword"] == DEV_PASSWORD
    assert DEV_PASSWORD not in response.content.decode("latin-1")


# exact media host allowlist


@pytest.mark.parametrize(
    "host",
    [
        "api.screenscraper.fr",
        "neoclone.screenscraper.fr",
        "www.screenscraper.fr",
        "screenscraper.fr",
    ],
)
def test_download_media_accepts_each_allowlisted_host(host: str) -> None:
    """Each of the four exact ScreenScraper hosts is downloaded from, with credentials."""
    client, seen = _client_for(lambda request: httpx.Response(200, content=_image()))

    media = client.download_media(f"https://{host}/a?media=ss1", kind="wheel")

    assert media.extension == "webp"
    assert [request.url.host for request in seen] == [host]
    assert seen[0].url.params["devpassword"] == DEV_PASSWORD


@pytest.mark.parametrize(
    "url",
    [
        "https://other.screenscraper.fr/a",
        "https://media.screenscraper.fr/a",
        "https://evil.com/a",
        "https://screenscraper.fr.evil.com/a",
        "https://evil.com\\.screenscraper.fr/a",
        "http://api.screenscraper.fr/a",
        "https://api.screenscraper.fr:8443/a",
    ],
)
def test_download_media_refuses_hosts_outside_the_allowlist(url: str) -> None:
    """Any other host (even under screenscraper.fr) is refused before any request is sent."""
    client, seen = _client_for(lambda request: httpx.Response(200, content=_image()))

    with pytest.raises(MediaDownloadError, match="hôte non autorisé"):
        client.download_media(url, kind="wheel")

    assert seen == []
    assert _leftovers() == []


def test_media_hosts_constant_is_the_exact_set() -> None:
    """The allowlist holds exactly the four known hosts."""
    assert client_module.MEDIA_HOSTS == {
        "api.screenscraper.fr",
        "neoclone.screenscraper.fr",
        "www.screenscraper.fr",
        "screenscraper.fr",
    }


def test_redirect_to_a_host_outside_the_allowlist_is_refused() -> None:
    """A redirect to an unlisted screenscraper.fr host is never requested."""
    client, seen = _client_for(
        lambda request: httpx.Response(
            302, headers={"location": "https://other.screenscraper.fr/b"}
        )
    )

    with pytest.raises(MediaDownloadError, match="hôte non autorisé"):
        client.download_media("https://api.screenscraper.fr/a", kind="wheel")

    assert [request.url.host for request in seen] == ["api.screenscraper.fr"]


@pytest.mark.django_db
def test_import_game_is_cancelled_for_a_media_on_a_refused_host(
    api: FakeApi, caplog: pytest.LogCaptureFixture
) -> None:
    """A media URL on an unlisted host cancels the import; nothing is requested from that host."""
    for media in api.game["response"]["jeu"]["medias"]:
        if media["type"] == "ss":
            media["url"] = "https://evil.example.com/shot.png"
    caplog.set_level(logging.DEBUG)
    before = _stored()

    with pytest.raises(IncompleteImportError) as raised:
        _import_sonic(api)

    assert "capture d'écran (hôte non autorisé)" in raised.value.message
    assert all(request.url.host != "evil.example.com" for request in api.requests)
    _assert_no_secret(caplog.text)
    _assert_nothing_imported(before)


# timeouts


@pytest.mark.parametrize("timeout", [client_module.API_TIMEOUT, client_module.MEDIA_TIMEOUT])
def test_http_timeouts_are_60_seconds_with_a_10_second_connect(timeout: httpx.Timeout) -> None:
    """API and media requests wait 60 s for data but only 10 s to connect."""
    assert timeout.read == 60
    assert timeout.write == 60
    assert timeout.pool == 60
    assert timeout.connect == 10


def test_clients_are_built_with_those_timeouts() -> None:
    """The short-lived httpx clients use the API and media timeouts."""
    client = ScreenScraperClient()

    with client._http(client_module.API_TIMEOUT) as http:
        assert http.timeout == client_module.API_TIMEOUT
    with client._http(client_module.MEDIA_TIMEOUT) as http:
        assert http.timeout == client_module.MEDIA_TIMEOUT


# cross-process lock


def _hold_lock_elsewhere(directory: Path) -> int:
    """Take the ScreenScraper lock on a separate file descriptor; return it."""
    directory.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(directory / client_module.LOCK_FILE_NAME, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(descriptor, fcntl.LOCK_EX)
    return descriptor


def test_network_lock_file_is_private_and_lives_in_the_lock_directory(tmp_path: Path) -> None:
    """The lock file is created with mode 0600 in the lock directory."""
    with client_module.network_lock():
        lock_file = tmp_path / "locks" / client_module.LOCK_FILE_NAME
        assert lock_file.exists()

    assert stat.S_IMODE(lock_file.stat().st_mode) == 0o600
    assert client_module.LOCK_FILE_NAME == "screenscraper.lock"


def test_network_lock_serializes_concurrent_exchanges() -> None:
    """Overlapping callers never hold the lock at the same time."""
    state = {"active": 0, "peak": 0, "runs": 0}
    guard = threading.Lock()
    errors: list[BaseException] = []

    def worker() -> None:
        """Enter the lock, record the overlap, hold it briefly."""
        try:
            with client_module.network_lock():
                with guard:
                    state["active"] += 1
                    state["peak"] = max(state["peak"], state["active"])
                time.sleep(0.03)
                with guard:
                    state["active"] -= 1
                    state["runs"] += 1
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert errors == []
    assert state["runs"] == 5
    assert state["peak"] == 1


def test_network_lock_is_released_after_an_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    """An error inside the locked block does not keep the lock."""
    monkeypatch.setattr(client_module, "LOCK_WAIT", 0.2)
    monkeypatch.setattr(client_module, "LOCK_POLL", 0.01)

    with pytest.raises(RuntimeError, match="boom"):
        with client_module.network_lock():
            raise RuntimeError("boom")

    with client_module.network_lock():
        pass


def test_network_lock_gives_up_with_rate_limited_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """When another holder keeps the lock past `wait`, RateLimitedError is raised."""
    monkeypatch.setattr(client_module, "LOCK_POLL", 0.02)
    descriptor = _hold_lock_elsewhere(tmp_path / "locks")
    try:
        started = time.monotonic()
        with pytest.raises(RateLimitedError):
            with client_module.network_lock(wait=0.2):
                pytest.fail("the lock must not be acquired")
        waited = time.monotonic() - started
    finally:
        os.close(descriptor)

    assert 0.15 <= waited < 5


def test_lock_wait_defaults() -> None:
    """The lock waits at most 60 s, polling every 0.1 s."""
    assert client_module.LOCK_WAIT == 60
    assert client_module.LOCK_POLL == 0.1


def test_api_call_fails_with_rate_limited_error_when_the_lock_is_held(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An API call that cannot get the lock raises RateLimitedError and sends nothing."""
    monkeypatch.setattr(client_module, "LOCK_WAIT", 0.1)
    monkeypatch.setattr(client_module, "LOCK_POLL", 0.02)
    client, seen = _client_for(lambda request: httpx.Response(200, json=SYSTEMS_PAYLOAD))
    descriptor = _hold_lock_elsewhere(tmp_path / "locks")
    try:
        with pytest.raises(RateLimitedError):
            client.get_game(game_id=3)
    finally:
        os.close(descriptor)

    assert seen == []


def test_media_download_is_skipped_when_the_lock_is_held(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A media download that cannot get the lock fails as a skippable MediaDownloadError."""
    monkeypatch.setattr(client_module, "LOCK_WAIT", 0.1)
    monkeypatch.setattr(client_module, "LOCK_POLL", 0.02)
    client, seen = _client_for(lambda request: httpx.Response(200, content=_image()))
    descriptor = _hold_lock_elsewhere(tmp_path / "locks")
    try:
        with pytest.raises(MediaDownloadError) as raised:
            client.download_media("https://api.screenscraper.fr/a", kind="wheel")
    finally:
        os.close(descriptor)

    assert "déjà sollicité" in raised.value.message
    assert seen == []
    assert _leftovers() == []


def test_lock_directory_is_the_absolute_cache_location(settings: Settings, tmp_path: Path) -> None:
    """With a file cache at an absolute path, the lock lives beside the cache files."""
    settings.CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
            "LOCATION": str(tmp_path / "shared-cache"),
        }
    }

    assert REAL_LOCK_DIRECTORY() == tmp_path / "shared-cache"


def test_lock_directory_falls_back_to_var_cache_under_a_memory_cache(settings: Settings) -> None:
    """Under the LocMem cache (non-path LOCATION), the lock goes to BASE_DIR/var/cache."""
    assert settings.CACHES["default"]["BACKEND"].endswith("LocMemCache")

    assert REAL_LOCK_DIRECTORY() == ROOT / "var" / "cache"


# import deadline


class _SlowInfoApi:
    """Wrap a FakeApi so that jeuInfos takes a given real time."""

    def __init__(self, api: FakeApi, delay: float, media_delay: float = 0.0) -> None:
        """Remember the fake server and the delays."""
        self.api = api
        self.delay = delay
        self.media_delay = media_delay
        self.budgets: list[float] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Delay the game lookup (and each media), answer everything else normally."""
        if request.url.path.endswith("/jeuInfos.php"):
            time.sleep(self.delay)
        elif "/api2/media" in request.url.path:
            time.sleep(self.media_delay)
        return self.api(request)

    def client(self) -> ScreenScraperClient:
        """Return a client that records the budget time left at each media download."""
        recorder = self.budgets

        class Recording(_Client):
            """Record how many seconds the import budget has left."""

            def download_media(
                self,
                url: str,
                *,
                kind: str,
                directory: Path | None = None,
                budget: ByteBudget | None = None,
            ) -> MediaFile:
                """Note the remaining time, then download."""
                if budget is not None:
                    recorder.append(budget.seconds_left())
                return super().download_media(url, kind=kind, directory=directory, budget=budget)

        return Recording(transport=httpx.MockTransport(self), sleep=lambda _: None)


@pytest.mark.django_db
def test_import_deadline_starts_before_the_game_lookup(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slow get_game eats into the media window of the import budget."""
    monkeypatch.setattr(catalog_services, "ByteBudget", lambda: ByteBudget(seconds=5.0))
    slow = _SlowInfoApi(api, delay=0.3)

    catalog_services.import_game(screenscraper_id=3, system_id=1, client=slow.client())

    assert slow.budgets
    assert slow.budgets[0] < 4.8


@pytest.mark.django_db
def test_import_with_a_lookup_slower_than_the_deadline_is_cancelled_without_saving(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """If get_game leaves under MIN_TIME_LEFT, no media is fetched and nothing is saved."""
    monkeypatch.setattr(catalog_services, "ByteBudget", lambda: ByteBudget(seconds=1.3))
    slow = _SlowInfoApi(api, delay=0.5)
    caplog.set_level(logging.WARNING)
    before = _stored()

    with pytest.raises(IncompleteImportError) as raised:
        catalog_services.import_game(screenscraper_id=3, system_id=1, client=slow.client())

    assert "(délai dépassé)" in raised.value.message
    assert api.count("mediaJeu.php") == 0
    assert api.count("mediaVideoJeu.php") == 0
    assert "Import deadline reached" in caplog.text
    _assert_nothing_imported(before)


@pytest.mark.django_db
def test_import_stops_starting_media_requests_once_the_deadline_is_reached(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Slow media use the budget up: later media are not requested and the import is cancelled."""
    monkeypatch.setattr(catalog_services, "ByteBudget", lambda: ByteBudget(seconds=1.6))
    slow = _SlowInfoApi(api, delay=0.0, media_delay=0.4)
    caplog.set_level(logging.WARNING)
    before = _stored()

    with pytest.raises(IncompleteImportError) as raised:
        catalog_services.import_game(screenscraper_id=3, system_id=1, client=slow.client())

    media_requests = api.count("mediaJeu.php") + api.count("mediaVideoJeu.php")
    total = len(api.game["response"]["jeu"]["medias"])
    assert 0 < media_requests < total - 3
    assert "Import deadline reached" in caplog.text
    assert "(délai dépassé)" in raised.value.message
    _assert_nothing_imported(before)


def _spy_lock_waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record the `wait` each network_lock() call is given, still taking the real lock."""
    waits: list[float] = []
    original = client_module.network_lock

    def spy(*, wait: float = client_module.LOCK_WAIT) -> AbstractContextManager[None]:
        """Record the wait, then delegate."""
        waits.append(wait)
        return original(wait=wait)

    monkeypatch.setattr(client_module, "network_lock", spy)
    return waits


def _timeouts(requests: list[httpx.Request]) -> list[dict[str, float | None]]:
    """Return the httpx timeout extension of each request."""
    return [dict(request.extensions["timeout"]) for request in requests]


def test_media_hop_with_little_time_left_gets_small_timeout_and_lock_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With ~1.5 s left, a media hop uses timeouts and a lock wait far below the defaults."""
    waits = _spy_lock_waits(monkeypatch)
    client, seen = _client_for(lambda request: httpx.Response(200, content=_image()))

    client.download_media(
        "https://api.screenscraper.fr/a", kind="wheel", budget=ByteBudget(seconds=1.5)
    )

    assert len(waits) == 1
    assert 0 < waits[0] <= 1.5
    timeout = _timeouts(seen)[0]
    assert timeout["read"] is not None
    assert timeout["connect"] is not None
    assert 0 < timeout["read"] <= 1.5
    assert 0 < timeout["connect"] <= 1.5


def test_every_redirect_hop_is_capped_by_the_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each hop of a redirect chain gets its own capped lock wait and timeout."""
    waits = _spy_lock_waits(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        """Redirect once, then serve the image."""
        if request.url.path == "/a":
            return httpx.Response(302, headers={"location": "https://www.screenscraper.fr/b"})
        return httpx.Response(200, content=_image())

    client, seen = _client_for(handler)

    client.download_media(
        "https://api.screenscraper.fr/a", kind="wheel", budget=ByteBudget(seconds=2.0)
    )

    assert len(waits) == 2
    assert all(0 < wait <= 2.0 for wait in waits)
    assert all((timeout["read"] or 0) <= 2.0 for timeout in _timeouts(seen))


@pytest.mark.django_db
def test_get_game_inside_an_import_gets_capped_values(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    """During an import, API calls use the remaining time as lock wait and timeouts."""
    waits = _spy_lock_waits(monkeypatch)
    monkeypatch.setattr(catalog_services, "ByteBudget", lambda: ByteBudget(seconds=6.0))

    _import_sonic(api)

    timeout = dict(api.last("jeuInfos.php").extensions["timeout"])
    assert timeout["read"] is not None
    assert timeout["connect"] is not None
    assert 0 < timeout["read"] <= 6.0
    assert 0 < timeout["connect"] <= 6.0
    assert waits
    assert all(0 < wait <= 6.0 for wait in waits)


def test_api_calls_outside_an_import_keep_the_default_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Search, systems and a bare get_game use 60 s, 10 s connect and a 60 s lock wait."""
    waits = _spy_lock_waits(monkeypatch)
    api_server = FakeApi()
    client = api_server.client()

    client.list_systems()
    client.search_games(name="sonic", system_id=None)
    client.get_game(game_id=3)

    assert waits
    assert set(waits) == {60.0}
    for timeout in _timeouts(api_server.requests):
        assert timeout["read"] == 60
        assert timeout["connect"] == 10


@pytest.mark.parametrize("seconds", [0.0, 0.5])
def test_api_call_with_under_a_second_left_is_unavailable(seconds: float) -> None:
    """Less than MIN_TIME_LEFT left: an API call fails as UnavailableError, nothing is sent."""
    client, seen = _client_for(lambda request: httpx.Response(200, json=SAMPLE))

    with pytest.raises(UnavailableError):
        client.get_game(game_id=3, budget=ByteBudget(seconds=seconds))

    assert seen == []


@pytest.mark.parametrize("seconds", [0.0, 0.5])
def test_media_hop_with_under_a_second_left_is_refused(seconds: float) -> None:
    """Less than MIN_TIME_LEFT left: a media hop fails as MediaDownloadError, nothing is sent."""
    client, seen = _client_for(lambda request: httpx.Response(200, content=_image()))

    with pytest.raises(MediaDownloadError):
        client.download_media(
            "https://api.screenscraper.fr/a", kind="wheel", budget=ByteBudget(seconds=seconds)
        )

    assert seen == []
    assert _leftovers() == []


def test_min_time_left_is_one_second() -> None:
    """The minimum time to start an exchange is one second."""
    assert client_module.MIN_TIME_LEFT == 1.0


def test_budget_caps_waits_and_timeouts_by_the_time_left() -> None:
    """cap_wait and cap_timeout never exceed the seconds left, nor the defaults."""
    budget = ByteBudget(seconds=3.0)

    assert 0 < budget.cap_wait(60.0) <= 3.0
    assert budget.cap_wait(1.0) == 1.0
    capped = budget.cap_timeout(client_module.API_TIMEOUT)
    assert capped.read is not None
    assert capped.connect is not None
    assert 0 < capped.read <= 3.0
    assert 0 < capped.connect <= 3.0
    roomy = ByteBudget(seconds=500.0).cap_timeout(client_module.API_TIMEOUT)
    assert roomy.read == 60
    assert roomy.connect == 10


def test_throttle_sleep_is_capped_by_the_budget() -> None:
    """Inside an import, the throttle never sleeps longer than the time left."""
    api_server = FakeApi()
    cache.set(client_module.CACHE_KEY_MIN_INTERVAL, 60.0, 600)
    cache.set(client_module.CACHE_KEY_LAST_CALL, time.time(), 600)

    api_server.client().get_game(game_id=3, budget=ByteBudget(seconds=3.0))

    assert len(api_server.sleeps) == 1
    assert 0 < api_server.sleeps[0] <= 3.0


def test_throttle_sleep_without_a_budget_keeps_the_default_cap() -> None:
    """Outside an import, the throttle sleeps up to MAX_THROTTLE_WAIT."""
    api_server = FakeApi()
    cache.set(client_module.CACHE_KEY_MIN_INTERVAL, 60.0, 600)
    cache.set(client_module.CACHE_KEY_LAST_CALL, time.time(), 600)

    api_server.client().get_game(game_id=3)

    assert api_server.sleeps == [client_module.MAX_THROTTLE_WAIT]


def test_throttle_runs_while_the_lock_is_held(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """_throttle is called with the cross-process lock taken (a second descriptor cannot get it)."""
    held: list[bool] = []
    original = ScreenScraperClient._throttle

    def probe(self: ScreenScraperClient, interval: float, budget: ByteBudget | None) -> None:
        """Try to take the lock from another descriptor, then run the real throttle."""
        path = tmp_path / "locks" / client_module.LOCK_FILE_NAME
        descriptor = os.open(path, os.O_RDWR)
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                held.append(True)
            else:
                held.append(False)
                fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)
        original(self, interval, budget)

    monkeypatch.setattr(ScreenScraperClient, "_throttle", probe)
    cache.set(client_module.CACHE_KEY_MIN_INTERVAL, 0.01, 600)

    FakeApi().client().get_game(game_id=3)

    assert held == [True]


def test_two_threads_are_spaced_by_at_least_the_interval() -> None:
    """Concurrent calls queue on the lock and the throttle keeps them one interval apart."""
    cache.set(client_module.CACHE_KEY_MIN_INTERVAL, 0.4, 600)
    stamps: list[float] = []
    errors: list[BaseException] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Record when the request reaches the server."""
        stamps.append(time.time())
        return httpx.Response(200, json=SYSTEMS_PAYLOAD)

    def worker() -> None:
        """Make one throttled call with a real sleep."""
        client = _Client(transport=httpx.MockTransport(handler))
        try:
            client._call("systemesListe", {})
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert errors == []
    assert len(stamps) == 2
    assert abs(stamps[1] - stamps[0]) >= 0.35


# all-or-nothing imports with retries


Outcome = Callable[[httpx.Request], httpx.Response]


def _status(code: int) -> Outcome:
    """Return an outcome that answers with the given HTTP status."""
    return lambda request: httpx.Response(code)


def _timeout(request: httpx.Request) -> httpx.Response:
    """Fail like a read timeout."""
    raise httpx.ReadTimeout("slow")


def _too_large(request: httpx.Request) -> httpx.Response:
    """Announce a body bigger than the image limit."""
    size = str(client_module.IMAGE_MAX_BYTES + 1)
    return httpx.Response(200, headers={"content-length": size}, content=b"x")


class _Scripted:
    """Wrap a FakeApi: matching requests first consume a queue of scripted outcomes."""

    def __init__(self, api: FakeApi) -> None:
        """Start with no script."""
        self.api = api
        self.queues: dict[str, list[Outcome]] = {}
        self.pauses: list[float] = []
        self.seen: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Answer from the script when a key matches the URL, else like the fake API."""
        url = str(request.url)
        self.seen.append(url)
        for key, queue in self.queues.items():
            if key in url and queue:
                return queue.pop(0)(request)
        return self.api(request)

    def client(self) -> _Client:
        """Return a client whose sleep (throttle and back-off) is only recorded."""
        return _Client(transport=httpx.MockTransport(self), sleep=self.pauses.append)

    def hits(self, key: str) -> int:
        """Return how many requests had the key in their URL."""
        return sum(1 for url in self.seen if key in url)

    def backoffs(self) -> list[float]:
        """Return the recorded retry pauses (the throttle only ever sleeps a few milliseconds)."""
        return [pause for pause in self.pauses if pause >= 1.0]


def _import_with(script: _Scripted) -> int:
    """Import the sample game through a scripted client."""
    return catalog_services.import_game(screenscraper_id=3, system_id=1, client=script.client())


@pytest.mark.django_db
def test_import_retries_a_transient_failure_with_a_2_then_4_second_pause(api: FakeApi) -> None:
    """A 503 then a timeout then success: 3 requests, pauses of 2 s and 4 s, import succeeds."""
    script = _Scripted(api)
    script.queues["media=ss1"] = [_status(503), _timeout]

    game_id = _import_with(script)

    assert len(games_services.get_game_detail(game_id).media["screenshot"]) == 2
    assert script.hits("media=ss1") == 3
    assert script.backoffs() == [2.0, 4.0]


@pytest.mark.django_db
def test_import_retries_a_429_and_a_5xx_but_not_other_statuses(api: FakeApi) -> None:
    """429 and 500 are transient; the import succeeds on the third attempt."""
    script = _Scripted(api)
    script.queues["media=ss1"] = [_status(429), _status(500)]

    _import_with(script)

    assert script.hits("media=ss1") == 3


@pytest.mark.django_db
def test_import_tries_the_fallback_after_three_transient_failures(api: FakeApi) -> None:
    """Three failures of video-normalized give it up; the plain video is then used."""
    script = _Scripted(api)
    script.queues["media=video-normalized"] = [_status(503)] * 3

    game_id = _import_with(script)

    assert len(games_services.get_game_detail(game_id).media["video"]) == 1
    assert script.hits("media=video-normalized") == 3
    assert script.hits("media=video&") == 1
    assert script.backoffs() == [2.0, 4.0]


@pytest.mark.django_db
def test_import_is_cancelled_when_the_fallback_fails_too(api: FakeApi) -> None:
    """Both video URLs fail 3 times: 6 attempts, the primary's reason is reported."""
    script = _Scripted(api)
    script.queues["media=video-normalized"] = [_status(503)] * 3
    script.queues["media=video&"] = [_status(502)] * 3
    before = _stored()

    with pytest.raises(IncompleteImportError) as raised:
        _import_with(script)

    assert "vidéo (indisponible (HTTP 503))" in raised.value.message
    assert script.hits("media=video-normalized") == 3
    assert script.hits("media=video&") == 3
    assert script.backoffs() == [2.0, 4.0, 2.0, 4.0]
    _assert_nothing_imported(before)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("404", "indisponible (HTTP 404)"),
        ("too_large", "trop volumineux"),
        ("junk", "image invalide"),
        ("host", "hôte non autorisé"),
    ],
)
def test_import_does_not_retry_a_permanent_failure(
    api: FakeApi, caplog: pytest.LogCaptureFixture, case: str, reason: str
) -> None:
    """A 404, an oversized or invalid file and a refused host are tried once, with no pause."""
    script = _Scripted(api)
    if case == "404":
        script.queues["media=ss1"] = [_status(404)]
    elif case == "too_large":
        script.queues["media=ss1"] = [_too_large]
    elif case == "junk":
        api.junk = {"media=ss1"}
    else:
        for media in api.game["response"]["jeu"]["medias"]:
            if media["url"].endswith("media=ss1"):
                media["url"] = "https://evil.example.com/a?media=ss1"
    caplog.set_level(logging.WARNING)

    with pytest.raises(IncompleteImportError) as raised:
        _import_with(script)

    assert f"capture d'écran ({reason})" in raised.value.message
    attempts = [record.getMessage() for record in caplog.records if "Media attempt" in record.msg]
    assert len(attempts) == 1
    assert "attempt 1/3" in attempts[0]
    assert script.hits("evil.example.com") == 0
    assert script.backoffs() == []


@pytest.mark.django_db
@pytest.mark.parametrize("code", [404, 403, 410])
def test_import_requests_a_client_error_exactly_once(api: FakeApi, code: int) -> None:
    """A 4xx other than 429 is never retried: exactly one request to that URL."""
    script = _Scripted(api)
    script.queues["media=ss1"] = [_status(code)] * 3

    with pytest.raises(IncompleteImportError):
        _import_with(script)

    assert script.hits("media=ss1") == 1


@pytest.mark.django_db
def test_backoff_is_capped_by_the_time_left_in_the_budget(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With 2.5 s left, the second pause is the time left, not 4 s."""
    monkeypatch.setattr(catalog_services, "ByteBudget", lambda: ByteBudget(seconds=2.5))
    script = _Scripted(api)
    script.queues["media=ss1"] = [_status(503)] * 3

    with pytest.raises(IncompleteImportError):
        _import_with(script)

    first, second = script.backoffs()
    assert first == 2.0
    assert 2.0 < second <= 2.5


def _wheel_ref() -> parsing.MediaRef:
    """Return a media reference to a wheel on an allowed host."""
    return parsing.MediaRef(kind="wheel", url="https://api.screenscraper.fr/a", format="png")


def test_lock_wait_timeout_is_transient_and_retried(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A media hop that cannot take the lock is retried after the back-off and then succeeds."""
    monkeypatch.setattr(client_module, "LOCK_WAIT", 0.05)
    monkeypatch.setattr(client_module, "LOCK_POLL", 0.01)
    descriptor = _hold_lock_elsewhere(tmp_path / "locks")
    pauses: list[float] = []

    def release_on_pause(seconds: float) -> None:
        """Record the pause and let the other holder go."""
        pauses.append(seconds)
        os.close(descriptor)

    client = _Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=_image())),
        sleep=release_on_pause,
    )

    result = catalog_services._attempt_url(
        client, _wheel_ref(), _wheel_ref().url, WORK_DIR["path"], ByteBudget()
    )

    assert isinstance(result, MediaFile)
    assert pauses == [2.0]


def test_lock_wait_timeout_for_good_gives_up_after_three_attempts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """If the lock is never free, the media fails after 3 attempts with a busy-service reason."""
    monkeypatch.setattr(client_module, "LOCK_WAIT", 0.02)
    monkeypatch.setattr(client_module, "LOCK_POLL", 0.01)
    descriptor = _hold_lock_elsewhere(tmp_path / "locks")
    pauses: list[float] = []
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Record and answer; never reached while the lock is held."""
        seen.append(request)
        return httpx.Response(200, content=_image())

    client = _Client(transport=httpx.MockTransport(handler), sleep=pauses.append)
    try:
        result = catalog_services._attempt_url(
            client, _wheel_ref(), _wheel_ref().url, WORK_DIR["path"], ByteBudget()
        )
    finally:
        os.close(descriptor)

    assert result == "service occupé"
    assert pauses == [2.0, 4.0]
    assert seen == []


@pytest.mark.django_db
def test_failed_refresh_leaves_the_game_rows_and_files_untouched(
    api: FakeApi, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
) -> None:
    """A refresh cancelled for a missing media changes no field, row or file of the game."""
    game_id = _import_sonic(api)
    before = games_services.get_game_detail(game_id)
    stored_before = _stored()
    genres_before = [tag.name for tag in tags_services.tags_for_games([game_id])[game_id]]
    cache.clear()
    api.game["response"]["jeu"]["noms"] = [{"region": "eu", "text": "Changé"}]
    api.game["response"]["jeu"]["genres"] = []
    api.failing = {"media=ss2"}

    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        with pytest.raises(IncompleteImportError):
            catalog_services.refresh_game(game_id=game_id, client=api.client())

    assert callbacks == []
    assert games_services.get_game_detail(game_id) == before
    assert _stored() == stored_before
    assert games_services.list_games().count() == 1
    assert [tag.name for tag in tags_services.tags_for_games([game_id])[game_id]] == genres_before


@pytest.mark.django_db
def test_import_view_reports_every_failed_kind_and_redirects_to_the_search(
    client: Client, api: FakeApi
) -> None:
    """The import view flashes the incomplete-import message and returns to the search page."""
    api.failing = {"media=ss2", "mediaManuelJeu.php"}
    api.junk = {"media=fanart"}
    _superuser(client)
    before = _stored()

    response = client.post(IMPORT_URL, {"screenscraper_id": 3, "system_id": 1})

    assert response.status_code == 302
    assert response["Location"] == SEARCH_URL
    flashed = _messages(response)
    assert len(flashed) == 1
    assert flashed[0].startswith("Import annulé : médias non récupérés : ")
    assert "capture d'écran (indisponible (HTTP 500))" in flashed[0]
    assert "fan art (image invalide)" in flashed[0]
    assert "manuel (indisponible (HTTP 500))" in flashed[0]
    assert flashed[0].endswith("Rien n'a été modifié, réessayez.")
    _assert_nothing_imported(before)


@pytest.mark.django_db
def test_refresh_view_reports_the_incomplete_import_and_keeps_the_game(
    client: Client, api: FakeApi
) -> None:
    """The refresh view flashes the message, returns to the game's page and changes nothing."""
    game_id = _import_sonic(api)
    before = games_services.get_game_detail(game_id)
    stored_before = _stored()
    cache.clear()
    api.game["response"]["jeu"]["noms"] = [{"region": "eu", "text": "Changé"}]
    api.failing = {"mediaVideoJeu.php"}
    _superuser(client)

    response = client.post(f"/admin/screenscraper/actualiser/{game_id}/")

    assert response.status_code == 302
    assert response["Location"] == f"/admin/games/game/{game_id}/change/"
    flashed = _messages(response)
    assert len(flashed) == 1
    assert flashed[0].startswith("Import annulé : médias non récupérés : vidéo (")
    assert games_services.get_game_detail(game_id) == before
    assert _stored() == stored_before


@pytest.mark.django_db
def test_a_kind_screenscraper_does_not_offer_is_not_required(api: FakeApi) -> None:
    """A game without video and manual on ScreenScraper imports fine without them."""
    jeu = api.game["response"]["jeu"]
    jeu["medias"] = [
        media
        for media in jeu["medias"]
        if media["type"] not in ("video", "video-normalized", "manuel")
    ]

    game_id = _import_sonic(api)

    media = games_services.get_game_detail(game_id).media
    assert "video" not in media
    assert "manual" not in media
    assert "screenshot" in media
    assert api.count("mediaVideoJeu.php") == 0
    assert api.count("mediaManuelJeu.php") == 0


@pytest.mark.django_db
def test_cancelled_import_never_reaches_the_save_nor_the_genres(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When a media is missing, neither the game save, the genres nor any file deletion run."""

    def forbidden(**kwargs: object) -> Any:
        """Fail the test if called."""
        raise AssertionError("must not be called")

    monkeypatch.setattr(games_services, "save_game_metadata", forbidden)
    monkeypatch.setattr(tags_services, "set_game_genres", forbidden)
    monkeypatch.setattr(games_services, "delete_stored_files", forbidden)
    api.failing = {"mediaManuelJeu.php"}
    before = _stored()

    with pytest.raises(IncompleteImportError):
        _import_sonic(api)

    _assert_nothing_imported(before)


# fill_english_texts: English synopsis and genre names for games imported before the English mode


def _import_french_only(api: FakeApi) -> int:
    """Import the sample game with French texts only, then give the server its English texts."""
    jeu = api.game["response"]["jeu"]
    english_synopsis = copy.deepcopy(jeu["synopsis"])
    english_genres = copy.deepcopy(jeu["genres"])
    jeu["synopsis"] = [s for s in jeu["synopsis"] if s.get("langue") == "fr"]
    jeu["genres"] = [
        {**g, "noms": [n for n in g["noms"] if n.get("langue") == "fr"]} for g in jeu["genres"]
    ]
    game_id = _import_sonic(api)
    jeu["synopsis"], jeu["genres"] = english_synopsis, english_genres
    cache.clear()
    return game_id


@pytest.mark.django_db
def test_fill_english_texts_fills_synopsis_and_genres_without_media(api: FakeApi) -> None:
    """One API call, no media download: the English synopsis and genre names are stored."""
    game_id = _import_french_only(api)
    assert games_services.get_game_detail(game_id).synopsis_en == ""
    media_before = api.count("mediaJeu.php")
    infos_before = api.count("jeuInfos.php")

    result = catalog_services.fill_english_texts(game_id=game_id, client=api.client())

    assert result.synopsis_stored and result.has_english_synopsis
    assert api.count("jeuInfos.php") == infos_before + 1
    assert api.count("mediaJeu.php") == media_before
    detail = games_services.get_game_detail(game_id)
    assert detail.synopsis_en == "Dr. Robotnik has stolen the Chaos Emeralds."
    assert detail.synopsis == "Le Dr Robotnik a volé les Émeraudes du Chaos."
    with translation.override("en"):
        names = [tag.name for tag in tags_services.tags_for_games([game_id])[game_id]]
    assert names == ["Action", "Platform"]


@pytest.mark.django_db
def test_fill_english_texts_never_overwrites_an_english_synopsis(api: FakeApi) -> None:
    """A game that already has an English synopsis keeps it."""
    game_id = _import_sonic(api)
    api.game["response"]["jeu"]["synopsis"] = [{"langue": "en", "text": "Another text."}]
    cache.clear()

    result = catalog_services.fill_english_texts(game_id=game_id, client=api.client())

    assert not result.synopsis_stored and result.has_english_synopsis
    expected = "Dr. Robotnik has stolen the Chaos Emeralds."
    assert games_services.get_game_detail(game_id).synopsis_en == expected


@pytest.mark.django_db
def test_fill_english_texts_refuses_a_game_not_from_screenscraper(api: FakeApi) -> None:
    """A game created by hand has nothing to fetch."""
    game = games_services.create_game(title="Fait main", platform="PC")
    with pytest.raises(ScreenScraperError):
        catalog_services.fill_english_texts(game_id=game.pk, client=api.client())
    assert api.count("jeuInfos.php") == 0


@pytest.mark.django_db
def test_fill_english_texts_command_reports_each_game(api: FakeApi) -> None:
    """The command fills every imported game and reports one line per game."""
    from django.core.management import call_command

    game_id = _import_french_only(api)
    games_services.create_game(title="Fait main", platform="PC")
    out, err = io.StringIO(), io.StringIO()

    call_command("fill_english_texts", stdout=out, stderr=err)

    assert games_services.get_game_detail(game_id).synopsis_en != ""
    assert "English synopsis stored" in out.getvalue()
    assert "Done: 1 game(s), 0 failure(s)." in out.getvalue()
    assert err.getvalue() == ""


@pytest.mark.django_db
def test_fill_english_texts_command_needs_screenscraper(settings: Settings) -> None:
    """Without the ScreenScraper settings the command stops with a clear error."""
    from django.core.management import CommandError, call_command

    settings.SCREENSCRAPER_DEVID = ""
    with pytest.raises(CommandError):
        call_command("fill_english_texts")
