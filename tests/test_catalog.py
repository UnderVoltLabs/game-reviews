"""ScreenScraper catalog: parsing, pinned media hosts, all-or-nothing imports, retries, lock."""

import copy
import fcntl
import io
import json
import logging
import os
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.storage import default_storage
from django.test import Client
from django.utils import translation
from PIL import Image
from pytest_django import DjangoCaptureOnCommitCallbacks, Settings

from modules.catalog import client as client_module
from modules.catalog import parsing
from modules.catalog import services as catalog_services
from modules.catalog.client import (
    ByteBudget,
    IncompleteImportError,
    MediaDownloadError,
    RateLimitedError,
    ScreenScraperClient,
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
DEV_ID = "dev-id-x"
DEV_PASSWORD = "dev-secret-pw"
USER_ID = "user-id-x"
USER_PASSWORD = "user-secret-pw"
SECRETS = (DEV_PASSWORD, USER_PASSWORD)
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
    "response": {"systemes": [{"id": "1", "noms": {"nom_eu": "Megadrive"}}]}
}
WORK_DIR: dict[str, Path] = {}


def _image() -> bytes:
    """Return the bytes of a small generated PNG."""
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), (255, 0, 0)).save(buffer, format="PNG")
    return buffer.getvalue()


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


class FakeApi:
    """A fake ScreenScraper server for httpx.MockTransport; records every request."""

    def __init__(self) -> None:
        """Start with the sample game, one search result and a small PNG for every image."""
        self.requests: list[httpx.Request] = []
        self.game: Any = copy.deepcopy(SAMPLE)
        self.failing: set[str] = set()
        self.junk: set[str] = set()

    def count(self, endpoint: str) -> int:
        """Return how many requests hit the given endpoint file (e.g. jeuInfos.php)."""
        return sum(1 for request in self.requests if request.url.path.endswith(f"/{endpoint}"))

    def client(self) -> _Client:
        """Return a client wired to this fake server, with a sleep that does nothing."""
        return _Client(transport=httpx.MockTransport(self), sleep=lambda _: None)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Answer one request."""
        self.requests.append(request)
        path, url = request.url.path, str(request.url)
        if path.endswith("/ssuserInfos.php"):
            return httpx.Response(200, json={"response": {"ssuser": {"maxrequestspermin": "1000"}}})
        if any(part in url for part in self.failing):
            return httpx.Response(500)
        if any(part in url for part in self.junk):
            return httpx.Response(200, content=b"junk")
        json_endpoints = {
            "/api2/systemesListe.php": SYSTEMS_PAYLOAD,
            "/api2/jeuRecherche.php": SEARCH_PAYLOAD,
            "/api2/jeuInfos.php": self.game,
        }
        if path in json_endpoints:
            return httpx.Response(200, json=json_endpoints[path])
        media = {
            "/api2/mediaJeu.php": _image(),
            "/api2/mediaVideoJeu.php": FAKE_MP4,
            "/api2/mediaManuelJeu.php": FAKE_PDF,
        }
        return httpx.Response(200, content=media[path]) if path in media else httpx.Response(404)


def _client_for(
    handler: Callable[[httpx.Request], httpx.Response],
) -> tuple[_Client, list[httpx.Request]]:
    """Return a client on a custom handler and the list of requests it received."""
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        """Record the request, then answer it."""
        seen.append(request)
        return handler(request)

    return _Client(transport=httpx.MockTransport(wrapped), sleep=lambda _: None), seen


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


def _import_sonic(api: FakeApi) -> int:
    """Import the sample game through the service and return its local id."""
    return catalog_services.import_game(screenscraper_id=3, system_id=1, client=api.client())


def _assert_no_secret(text: str) -> None:
    """Fail if a password of the settings appears in the text."""
    for secret in SECRETS:
        assert secret not in text


def _stored() -> set[str]:
    """Return the names of every file stored under games/ and games/media/."""
    names: set[str] = set()
    for folder in ("games", "games/media"):
        if default_storage.exists(folder):
            names.update(f"{folder}/{name}" for name in default_storage.listdir(folder)[1])
    return names


def _assert_nothing_imported(stored_before: set[str]) -> None:
    """Assert that no game, tag or stored file was created."""
    assert games_services.list_games().count() == 0
    assert tags_services.list_tags() == []
    assert _stored() == stored_before


# parsing


def test_parse_game_sample() -> None:
    """The sample payload parses into the game, with French and English texts and genres."""
    info = parsing.parse_game(SAMPLE)

    assert info is not None
    assert (info.id, info.title, info.system_id, info.system_name) == (
        3,
        "Sonic the Hedgehog",
        1,
        "Megadrive",
    )
    assert info.rating == 8.5
    assert info.synopsis == "Le Dr Robotnik a volé les Émeraudes du Chaos."
    assert info.synopsis_en == "Dr. Robotnik has stolen the Chaos Emeralds."
    assert info.genres == ("Plateforme", "Action")
    assert info.genres_en == (("Plateforme", "Platform"), ("Action", "Action"))
    assert all(not parsing.has_credentials(media.url) for media in info.medias)


# client: secrets and pinned media hosts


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
    _assert_no_secret(caplog.text)


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example.com/a",
        "https://other.screenscraper.fr/a",
        "https://screenscraper.fr.evil.com/a",
        "http://api.screenscraper.fr/a",
    ],
)
def test_download_media_refuses_hosts_outside_the_allowlist(url: str) -> None:
    """Any host outside MEDIA_HOSTS (or plain http) is refused before any request is sent."""
    client, seen = _client_for(lambda request: httpx.Response(200, content=_image()))

    with pytest.raises(MediaDownloadError, match="hôte non autorisé"):
        client.download_media(url, kind="wheel")

    assert seen == []
    assert list(WORK_DIR["path"].iterdir()) == []


def test_download_media_refuses_a_redirect_outside_the_allowlist() -> None:
    """A redirect to a foreign host is never requested, so no credential reaches it."""
    client, seen = _client_for(
        lambda request: httpx.Response(302, headers={"location": "https://evil.example.com/steal"})
    )

    with pytest.raises(MediaDownloadError):
        client.download_media("https://api.screenscraper.fr/a", kind="wheel")

    assert {request.url.host for request in seen} == {"api.screenscraper.fr"}


def test_download_media_reencodes_images_and_authenticates_on_allowed_hosts() -> None:
    """An allowed host gets the credentials; bytes smuggled after the image are dropped."""
    polyglot = _image() + b"<script>alert(1)</script>%PDF-1.4"
    client, seen = _client_for(lambda request: httpx.Response(200, content=polyglot))

    media = client.download_media("https://api.screenscraper.fr/a?media=ss1", kind="fanart")

    assert seen[0].url.params["devpassword"] == DEV_PASSWORD
    assert seen[0].url.params["media"] == "ss1"
    content = media.path.read_bytes()
    assert b"<script>" not in content
    assert b"%PDF" not in content


# all-or-nothing import


@pytest.mark.django_db
def test_import_game_stores_metadata_media_and_genres(api: FakeApi) -> None:
    """The import stores the texts in both languages, every media locally, and the genres."""
    game_id = _import_sonic(api)

    detail = games_services.get_game_detail(game_id)
    assert (detail.title, detail.platform, detail.screenscraper_id) == (
        "Sonic the Hedgehog",
        "Megadrive",
        3,
    )
    assert detail.synopsis_en == "Dr. Robotnik has stolen the Chaos Emeralds."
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
    urls = [url for urls in detail.media.values() for url in urls]
    assert all(url.startswith("/media/") for url in urls)
    with translation.override("en"):
        english = [tag.name for tag in tags_services.tags_for_games([game_id])[game_id]]
    assert english == ["Action", "Platform"]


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
    assert "capture d'écran (indisponible (HTTP 500))" in message
    assert "fan art (image invalide)" in message
    assert "manuel (indisponible (HTTP 500))" in message
    _assert_no_secret(caplog.text)
    _assert_nothing_imported(before)


@pytest.mark.django_db
def test_failed_refresh_leaves_the_game_rows_and_files_untouched(
    api: FakeApi, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
) -> None:
    """A refresh cancelled for a missing media changes no field, row, genre or file of the game."""
    game_id = _import_sonic(api)
    before = games_services.get_game_detail(game_id)
    stored_before = _stored()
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
    assert len(tags_services.tags_for_games([game_id])[game_id]) == 2


# retries and deadline


Outcome = Callable[[httpx.Request], httpx.Response]


def _timeout(request: httpx.Request) -> httpx.Response:
    """Fail like a read timeout."""
    raise httpx.ReadTimeout("slow")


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

    def import_game(self) -> int:
        """Import the sample game through a client whose sleeps are only recorded."""
        client = _Client(transport=httpx.MockTransport(self), sleep=self.pauses.append)
        return catalog_services.import_game(screenscraper_id=3, system_id=1, client=client)

    def hits(self, key: str) -> int:
        """Return how many requests had the key in their URL."""
        return sum(1 for url in self.seen if key in url)

    def backoffs(self) -> list[float]:
        """Return the recorded retry pauses (the throttle only ever sleeps a few milliseconds)."""
        return [pause for pause in self.pauses if pause >= 1.0]


@pytest.mark.django_db
def test_import_retries_a_transient_failure_with_a_2_then_4_second_pause(api: FakeApi) -> None:
    """A 503 then a timeout then success: 3 requests, pauses of 2 s and 4 s, import succeeds."""
    script = _Scripted(api)
    script.queues["media=ss1"] = [lambda request: httpx.Response(503), _timeout]

    game_id = script.import_game()

    assert len(games_services.get_game_detail(game_id).media["screenshot"]) == 2
    assert script.hits("media=ss1") == 3
    assert script.backoffs() == [2.0, 4.0]


@pytest.mark.django_db
def test_import_does_not_retry_a_permanent_failure(api: FakeApi) -> None:
    """A 404 is tried once, with no pause, and cancels the import."""
    script = _Scripted(api)
    script.queues["media=ss1"] = [lambda request: httpx.Response(404)] * 3

    with pytest.raises(IncompleteImportError) as raised:
        script.import_game()

    assert "capture d'écran (indisponible (HTTP 404))" in raised.value.message
    assert script.hits("media=ss1") == 1
    assert script.backoffs() == []


@pytest.mark.django_db
def test_import_game_is_cancelled_at_the_import_deadline(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Once the import deadline passes, no new media is requested and nothing is saved."""
    now = [0.0]
    fake_time = SimpleNamespace(monotonic=lambda: now[0], time=time.time, sleep=time.sleep)
    monkeypatch.setattr(client_module, "time", fake_time)

    def handler(request: httpx.Request) -> httpx.Response:
        """Serve like the fake API, but let the clock jump while the first media downloads."""
        if request.url.path == "/api2/mediaJeu.php":
            now[0] = 1000.0
        return api(request)

    client = _Client(transport=httpx.MockTransport(handler), sleep=lambda _: None)
    before = _stored()

    with pytest.raises(IncompleteImportError) as raised:
        catalog_services.import_game(screenscraper_id=3, system_id=1, client=client)

    assert "vidéo (délai dépassé)" in raised.value.message
    assert api.count("mediaJeu.php") == 1
    assert api.count("mediaVideoJeu.php") == 0
    _assert_nothing_imported(before)


# cross-process lock


def test_network_lock_gives_up_with_rate_limited_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """When another process keeps the lock past the wait, RateLimitedError is raised."""
    monkeypatch.setattr(client_module, "LOCK_POLL", 0.02)
    (tmp_path / "locks").mkdir()
    descriptor = os.open(
        tmp_path / "locks" / client_module.LOCK_FILE_NAME, os.O_RDWR | os.O_CREAT, 0o600
    )
    fcntl.flock(descriptor, fcntl.LOCK_EX)
    try:
        with pytest.raises(RateLimitedError):
            with client_module.network_lock(wait=0.2):
                pytest.fail("the lock must not be acquired")
    finally:
        os.close(descriptor)

    assert client_module.LOCK_WAIT == 60


# fill_english_texts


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
    """One API call, no media download: the missing English synopsis and genre names are stored."""
    game_id = _import_french_only(api)
    assert games_services.get_game_detail(game_id).synopsis_en == ""
    media_before = api.count("mediaJeu.php")

    result = catalog_services.fill_english_texts(game_id=game_id, client=api.client())

    assert result.synopsis_stored
    assert api.count("mediaJeu.php") == media_before
    detail = games_services.get_game_detail(game_id)
    assert detail.synopsis_en == "Dr. Robotnik has stolen the Chaos Emeralds."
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

    assert not result.synopsis_stored
    expected = "Dr. Robotnik has stolen the Chaos Emeralds."
    assert games_services.get_game_detail(game_id).synopsis_en == expected


# admin views


def _superuser(client: Client) -> None:
    """Log a verified superuser in."""
    login_verified(client, User.objects.create_superuser("admin", "admin@example.com", "pw"))


@pytest.mark.django_db
def test_search_results_hide_every_remote_url(client: Client, api: FakeApi) -> None:
    """Results show a local thumbnail URL and never a ScreenScraper URL or credential."""
    _superuser(client)

    response = client.get(SEARCH_URL, {"nom": "sonic", "systeme": "1"})

    html = response.content.decode()
    assert response.status_code == 200
    assert "Sonic the Hedgehog" in html
    assert 'src="/admin/screenscraper/vignette/3/1/"' in html
    assert "screenscraper.fr" not in html
    assert DEV_ID not in html
    _assert_no_secret(html)


@pytest.mark.django_db
def test_import_view_refuses_get_and_imports_on_post(client: Client, api: FakeApi) -> None:
    """A GET imports nothing (405); a POST imports and opens the review form for the game."""
    _superuser(client)

    assert client.get(IMPORT_URL, {"screenscraper_id": 3, "system_id": 1}).status_code == 405
    assert api.requests == []

    response = client.post(IMPORT_URL, {"screenscraper_id": 3, "system_id": 1})

    game_id = games_services.find_game_by_screenscraper_id(screenscraper_id=3)
    assert game_id is not None
    assert response.status_code == 302
    assert response["Location"] == f"/admin/reviews/review/add/?game={game_id}"


@pytest.mark.django_db
def test_staff_without_permission_gets_403(client: Client, api: FakeApi) -> None:
    """A verified staff user without the game permissions gets 403 and triggers no request."""
    login_verified(client, User.objects.create_user("staff", password="pw", is_staff=True))

    assert client.get(SEARCH_URL, {"nom": "sonic"}).status_code == 403
    assert client.post(IMPORT_URL, {"screenscraper_id": 3, "system_id": 1}).status_code == 403
    assert client.post("/admin/screenscraper/actualiser/1/").status_code == 403
    assert api.requests == []
    assert games_services.list_games().count() == 0
