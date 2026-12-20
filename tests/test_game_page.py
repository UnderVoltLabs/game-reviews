"""Game page: the stills woven into the review, the video, the latest review and escaping."""

from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from django.test import Client
from pytest_django import Settings

from modules.games import services as games_services
from modules.games.services import GameMetadata, MediaFile
from modules.reviews import services as reviews_services
from modules.tags import services as tags_services

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32
XSS = "<script>alert(1)</script>"
BASE_METADATA = GameMetadata(
    screenscraper_id=3,
    screenscraper_system_id=1,
    title="Sonic the Hedgehog",
    platform="Megadrive",
    release_date=date(1991, 6, 23),
    publisher="Sega",
    developer="Sonic Team",
    players="1-2",
    synopsis="Le Dr Robotnik a volé les Émeraudes du Chaos.",
    community_rating=7.5,
)
SOURCE_DIR: dict[str, Path] = {}


@pytest.fixture(autouse=True)
def media_root(settings: Settings, tmp_path: Path) -> None:
    """Point MEDIA_ROOT and the source directory of MediaFile paths at temporary directories."""
    settings.MEDIA_ROOT = tmp_path / "media"
    SOURCE_DIR["path"] = tmp_path / "source"
    SOURCE_DIR["path"].mkdir()


def _media(kind: str, content: bytes = PNG, extension: str = "png") -> MediaFile:
    """Build a MediaFile backed by a new temporary file."""
    path = SOURCE_DIR["path"] / f"{uuid4().hex}.src"
    path.write_bytes(content)
    return MediaFile(kind=kind, path=path, extension=extension)


def _game(media: list[MediaFile], **overrides: Any) -> int:
    """Save a described game with the given media; return its id."""
    saved = games_services.save_game_metadata(
        metadata=replace(BASE_METADATA, **overrides), media=media
    )
    return saved.game_id


@pytest.mark.django_db
def test_game_page_weaves_the_stills_into_every_other_row() -> None:
    """Stills go on rows 0, 2 and 4 in kind order; the rest (or all, unreviewed) are leftovers."""
    kinds = ("support", "title_screen", "screenshot", "screenshot", "screenshot")
    game_id = _game([_media(kind) for kind in kinds])
    unreviewed = reviews_services.game_page(game_id=game_id)
    assert unreviewed.rows == []
    assert len(unreviewed.extra_images) == 5

    reviews_services.create_review(game_id=game_id, scores={"jouabilite": 7})
    page = reviews_services.game_page(game_id=game_id)

    media = page.detail.media
    assert [row.criterion for row in page.rows] == page.criteria
    assert [row.image.url if row.image else None for row in page.rows] == [
        media["screenshot"][0],
        None,
        media["screenshot"][1],
        None,
        media["screenshot"][2],
        None,
    ]
    assert [image.url for image in page.extra_images] == [
        media["title_screen"][0],
        media["support"][0],
    ]


@pytest.mark.django_db
def test_video_markup_only_when_the_game_has_a_video(client: Client) -> None:
    """The video, its screen hook and its script appear only for a game with a video."""
    with_video = _game([_media("fanart"), _media("video", MP4, "mp4")])
    without_video = _game([_media("fanart")], screenscraper_id=4, title="Muet")

    html_with = client.get(f"/jeux/{with_video}/").content.decode()
    html_without = client.get(f"/jeux/{without_video}/").content.decode()

    assert html_with.count("<video") == 1
    assert "data-game-video" in html_with
    assert html_with.count("game-video.js") == 1
    for hook in ("<video", "data-game-video", "game-video.js"):
        assert hook not in html_without


@pytest.mark.django_db
def test_game_page_shows_the_latest_review(client: Client) -> None:
    """With several reviews, the most recent one is shown."""
    game_id = _game([])
    reviews_services.create_review(
        game_id=game_id, scores={"jouabilite": 3}, published_on=date(2026, 1, 1)
    )
    reviews_services.create_review(
        game_id=game_id, scores={"jouabilite": 8}, published_on=date(2026, 6, 1)
    )

    html = client.get(f"/jeux/{game_id}/").content.decode()

    assert 'aria-label="Note : 8 sur 10"' in html
    assert 'aria-label="Note : 3 sur 10"' not in html


@pytest.mark.django_db
def test_game_page_missing_game_is_404(client: Client) -> None:
    """An unknown or malformed game id gives a 404."""
    for path in ("/jeux/999999/", "/jeux/abc/", "/en/games/999999/"):
        assert client.get(path).status_code == 404, path


@pytest.mark.django_db
def test_game_page_escapes_user_and_remote_text(client: Client) -> None:
    """A script in the title, synopsis, publisher, genre or a quote in an attribute is escaped."""
    game_id = _game(
        [_media("screenshot"), _media("video", MP4, "mp4")],
        title='x" onerror="alert(1)',
        synopsis=XSS,
        publisher=XSS,
    )
    tags_services.set_game_genres(game_id=game_id, names=[XSS])
    reviews_services.create_review(game_id=game_id, scores={"jouabilite": 5})

    html = client.get(f"/jeux/{game_id}/").content.decode()

    assert XSS not in html
    assert 'onerror="alert(1)' not in html
    assert html.count("&lt;script&gt;alert(1)&lt;/script&gt;") >= 3
