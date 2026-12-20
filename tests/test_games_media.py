"""Games services: metadata upsert and the media files stored for each game."""

import re
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.core.files.storage import default_storage
from django.db import transaction
from pytest_django import DjangoCaptureOnCommitCallbacks, Settings

from modules.games import services

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
UUID_NAME = re.compile(r"^games/(media/)?[0-9a-f]{32}\.(png|jpg)$")
BASE_METADATA = services.GameMetadata(
    screenscraper_id=3,
    screenscraper_system_id=1,
    title="Sonic the Hedgehog",
    platform="Megadrive",
    release_date=date(1991, 6, 23),
    publisher="Sega",
    developer="Sonic Team",
    players="1-2",
    synopsis="Un hérisson rapide.",
    community_rating=7.5,
)
SOURCE_DIR: dict[str, Path] = {}


@pytest.fixture(autouse=True)
def media_root(settings: Settings, tmp_path: Path) -> None:
    """Point MEDIA_ROOT and the source directory of MediaFile paths at temporary directories."""
    settings.MEDIA_ROOT = tmp_path / "media"
    SOURCE_DIR["path"] = tmp_path / "source"
    SOURCE_DIR["path"].mkdir()


def _save(media: list[services.MediaFile] | None = None, **overrides: Any) -> int:
    """Save the game with the given metadata changes and media; return its id."""
    metadata = replace(BASE_METADATA, **overrides)
    return services.save_game_metadata(metadata=metadata, media=media or []).game_id


def _file(kind: str, extension: str = "png") -> services.MediaFile:
    """Build a MediaFile backed by a new temporary file."""
    path = SOURCE_DIR["path"] / f"{uuid4().hex}.src"
    path.write_bytes(PNG)
    return services.MediaFile(kind=kind, path=path, extension=extension)


def _names(detail: services.GameDetail, *kinds: str) -> set[str]:
    """Return the storage names of the cover and of the media of the given kinds."""
    urls = [detail.image_url] if detail.image_url else []
    urls += [url for kind in kinds for url in detail.media.get(kind, [])]
    return {url.removeprefix("/media/") for url in urls}


def _stored() -> set[str]:
    """Return the names of every file stored under games/ and games/media/."""
    names: set[str] = set()
    for folder in ("games", "games/media"):
        if default_storage.exists(folder):
            names.update(f"{folder}/{name}" for name in default_storage.listdir(folder)[1])
    return names


@pytest.mark.django_db
def test_save_game_metadata_upserts_and_keeps_synopsis_en_when_missing() -> None:
    """The same ScreenScraper id updates the game; an empty English synopsis keeps the old one."""
    first = _save(synopsis_en="A fast hedgehog.")
    second = _save(title="Sonic 1", synopsis_en="")

    assert first == second
    assert services.list_games().count() == 1
    detail = services.get_game_detail(first)
    assert detail.title == "Sonic 1"
    assert detail.synopsis_en == "A fast hedgehog."
    _save(synopsis_en="Updated.")
    assert services.get_game_detail(first).synopsis_en == "Updated."
    assert _save(screenscraper_id=4) != first


@pytest.mark.django_db
def test_stored_files_get_random_names() -> None:
    """Stored names are a uuid and the extension, whatever the title says."""
    game_id = _save(media=[_file("box_2d"), _file("screenshot", "jpg")], title="../../etc/passwd")

    names = _names(services.get_game_detail(game_id), "screenshot")

    assert len(names) == 2
    assert all(UUID_NAME.match(name) for name in names)


@pytest.mark.django_db
@pytest.mark.parametrize(("kind", "extension"), [("manual", "html"), ("screenshot", "svg")])
def test_save_game_metadata_rejects_a_forbidden_extension(kind: str, extension: str) -> None:
    """A forbidden extension for the kind raises ValueError and saves neither game nor file."""
    before = _stored()

    with pytest.raises(ValueError, match="not allowed"):
        _save(media=[_file("box_3d"), _file(kind, extension)])

    assert services.list_games().count() == 0
    assert _stored() == before


@pytest.mark.django_db
def test_save_game_metadata_invalid_data_saves_nothing_and_cleans_files() -> None:
    """A validation error after a file was written removes that file and saves no game."""
    before = _stored()

    with pytest.raises(ValidationError):
        _save(media=[_file("box_2d")], title="")

    assert services.list_games().count() == 0
    assert _stored() == before


@pytest.mark.django_db
def test_refresh_replaces_only_the_given_kinds_on_commit(
    django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
) -> None:
    """A refresh replaces the cover and the listed kinds; old files go only once it commits."""
    game_id = _save(media=[_file("box_2d"), _file("screenshot"), _file("fanart")])
    old = services.get_game_detail(game_id)
    replaced = _names(old, "screenshot")
    kept = _names(old, "fanart") - _names(old)

    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        _save(media=[_file("box_2d", "jpg"), _file("screenshot", "jpg")])

    new = services.get_game_detail(game_id)
    assert _names(new, "fanart") - _names(new) == kept
    assert _names(new, "screenshot").isdisjoint(replaced)
    assert all(default_storage.exists(name) for name in replaced)
    for callback in callbacks:
        callback()
    assert not any(default_storage.exists(name) for name in replaced)
    assert all(default_storage.exists(name) for name in kept)


@pytest.mark.django_db
def test_rolled_back_refresh_keeps_the_old_game_and_files(
    django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
) -> None:
    """Inside an outer transaction that rolls back, the game and its old files stay."""
    game_id = _save(media=[_file("box_2d"), _file("screenshot")])
    before = services.get_game_detail(game_id)

    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        with pytest.raises(RuntimeError), transaction.atomic():
            _save(media=[_file("box_2d", "jpg"), _file("screenshot", "jpg")], title="Changé")
            raise RuntimeError("roll back")

    assert callbacks == []
    assert services.get_game_detail(game_id) == before
    assert all(default_storage.exists(name) for name in _names(before, "screenshot"))
