import logging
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
from pytest_django import DjangoAssertNumQueries, DjangoCaptureOnCommitCallbacks, Settings

from modules.games import services

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
UUID_NAME = re.compile(r"^[0-9a-f]{32}\.(png|jpg|webp|mp4|pdf)$")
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


def _metadata(**overrides: Any) -> services.GameMetadata:
    """Build a GameMetadata with sensible defaults."""
    return replace(BASE_METADATA, **overrides)


def _save(*, metadata: services.GameMetadata, media: list[services.MediaFile]) -> int:
    """Save a game and return only its id."""
    return services.save_game_metadata(metadata=metadata, media=media).game_id


def _file(kind: str, extension: str = "png", content: bytes = PNG) -> services.MediaFile:
    """Build a MediaFile backed by a new temporary file."""
    path = SOURCE_DIR["path"] / f"{uuid4().hex}.src"
    path.write_bytes(content)
    return services.MediaFile(kind=kind, path=path, extension=extension)


def _name(url: str) -> str:
    """Return the storage name of a /media/ URL."""
    assert url.startswith("/media/")
    return url.removeprefix("/media/")


def _stored() -> set[str]:
    """Return the names of every file stored under games/ and games/media/."""
    names: set[str] = set()
    for folder in ("games", "games/media"):
        try:
            names.update(f"{folder}/{name}" for name in default_storage.listdir(folder)[1])
        except FileNotFoundError:
            continue
    return names


# save_game_metadata


@pytest.mark.django_db
def test_save_game_metadata_creates_game() -> None:
    """A new ScreenScraper id creates a game with all its metadata."""
    game_id = _save(metadata=_metadata(), media=[])

    detail = services.get_game_detail(game_id)

    assert detail.title == "Sonic the Hedgehog"
    assert detail.platform == "Megadrive"
    assert detail.release_date == date(1991, 6, 23)
    assert detail.publisher == "Sega"
    assert detail.developer == "Sonic Team"
    assert detail.players == "1-2"
    assert detail.synopsis == "Un hérisson rapide."
    assert detail.community_rating == 7.5
    assert detail.screenscraper_id == 3
    assert detail.screenscraper_system_id == 1
    assert detail.image_url is None
    assert detail.media == {}


@pytest.mark.django_db
def test_save_game_metadata_upserts_by_screenscraper_id() -> None:
    """The same ScreenScraper id updates the game instead of duplicating it."""
    first = _save(metadata=_metadata(), media=[])
    second = _save(metadata=_metadata(title="Sonic 1", publisher="Sega Europe"), media=[])

    assert first == second
    assert services.list_games().count() == 1
    detail = services.get_game_detail(first)
    assert detail.title == "Sonic 1"
    assert detail.publisher == "Sega Europe"


@pytest.mark.django_db
def test_save_game_metadata_different_ids_make_two_games() -> None:
    """Two ScreenScraper ids make two games."""
    first = _save(metadata=_metadata(), media=[])
    second = _save(metadata=_metadata(screenscraper_id=4), media=[])

    assert first != second
    assert services.list_games().count() == 2


@pytest.mark.django_db
def test_save_game_metadata_stores_box_2d_as_cover() -> None:
    """The box_2d media is stored in Game.image with a uuid name, not as a GameMedia."""
    game_id = _save(metadata=_metadata(), media=[_file("box_2d")])

    detail = services.get_game_detail(game_id)

    assert detail.image_url is not None
    assert detail.image_url.startswith("/media/games/")
    assert UUID_NAME.match(_name(detail.image_url).removeprefix("games/"))
    assert "box_2d" not in detail.media
    assert detail.media == {}


@pytest.mark.django_db
def test_save_game_metadata_stores_other_kinds_with_uuid_names() -> None:
    """Every other kind is stored as a GameMedia under a random uuid file name."""
    media = [
        _file("box_3d"),
        _file("wheel", "webp"),
        _file("screenshot"),
        _file("screenshot", "jpg"),
        _file("title_screen"),
        _file("fanart", "jpg"),
        _file("support"),
        _file("video", "mp4", b"\x00\x00\x00\x18ftypmp42"),
        _file("manual", "pdf", b"%PDF-1.4"),
    ]

    game_id = _save(metadata=_metadata(), media=media)
    detail = services.get_game_detail(game_id)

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
    urls = [url for urls in detail.media.values() for url in urls]
    assert len(set(urls)) == len(urls)
    for url in urls:
        assert url.startswith("/media/games/media/")
        assert UUID_NAME.match(_name(url).removeprefix("games/media/"))
    assert detail.media["video"][0].endswith(".mp4")
    assert detail.media["manual"][0].endswith(".pdf")
    assert detail.media["screenshot"][1].endswith(".jpg")


@pytest.mark.django_db
def test_save_game_metadata_never_deletes_the_callers_files() -> None:
    """The source files are copied into storage; the caller's temp files stay on disk."""
    cover, shot = _file("box_2d"), _file("screenshot")

    game_id = _save(metadata=_metadata(), media=[cover, shot])
    _save(metadata=_metadata(), media=[_file("fanart")])

    assert cover.path.read_bytes() == PNG
    assert shot.path.read_bytes() == PNG
    detail = services.get_game_detail(game_id)
    assert default_storage.open(_name(detail.media["fanart"][0])).read() == PNG


@pytest.mark.django_db
def test_save_game_metadata_fails_cleanly_on_a_missing_source_file() -> None:
    """A MediaFile whose path does not exist raises and leaves no game and no stored file."""
    before = _stored()
    missing = services.MediaFile(
        kind="box_3d", path=SOURCE_DIR["path"] / "absent.src", extension="png"
    )

    with pytest.raises(FileNotFoundError):
        _save(metadata=_metadata(), media=[_file("box_2d"), missing])

    assert services.list_games().count() == 0
    assert _stored() == before


@pytest.mark.django_db
def test_save_game_metadata_ignores_the_client_file_name() -> None:
    """Stored names never contain the game title or anything but a uuid and the extension."""
    game_id = _save(metadata=_metadata(title="../../etc/passwd"), media=[_file("box_3d")])

    url = services.get_game_detail(game_id).media["box_3d"][0]

    assert "passwd" not in url
    assert ".." not in url


@pytest.mark.django_db
def test_save_game_metadata_rejects_unknown_kind() -> None:
    """An unknown media kind raises ValueError and saves neither game nor file."""
    before = _stored()

    with pytest.raises(ValueError, match="Unknown media kind"):
        _save(metadata=_metadata(), media=[_file("audio", "png")])

    assert services.list_games().count() == 0
    assert _stored() == before


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("kind", "extension"),
    [
        ("box_2d", "gif"),
        ("box_2d", "pdf"),
        ("box_3d", "pdf"),
        ("wheel", "mp4"),
        ("screenshot", "svg"),
        ("title_screen", "html"),
        ("fanart", "exe"),
        ("support", "mp4"),
        ("video", "png"),
        ("video", "webm"),
        ("manual", "png"),
        ("manual", "html"),
        ("screenshot", "PNG"),
        ("screenshot", ""),
    ],
)
def test_save_game_metadata_rejects_bad_extension(kind: str, extension: str) -> None:
    """A forbidden extension for the kind raises ValueError and saves nothing."""
    before = _stored()
    media = [_file("box_3d"), _file(kind, extension)]

    with pytest.raises(ValueError, match="not allowed"):
        _save(metadata=_metadata(), media=media)

    assert services.list_games().count() == 0
    assert _stored() == before


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("kind", "extension"),
    [
        ("box_2d", "png"),
        ("box_2d", "jpg"),
        ("box_3d", "webp"),
        ("fanart", "jpg"),
        ("video", "mp4"),
        ("manual", "pdf"),
    ],
)
def test_save_game_metadata_accepts_allowed_extension(kind: str, extension: str) -> None:
    """Each allowed kind and extension pair is saved."""
    game_id = _save(metadata=_metadata(), media=[_file(kind, extension)])

    detail = services.get_game_detail(game_id)
    urls = [detail.image_url] if kind == "box_2d" else detail.media[kind]
    assert urls[0] is not None
    assert urls[0].endswith(f".{extension}")


@pytest.mark.django_db
def test_save_game_metadata_invalid_data_saves_nothing_and_cleans_files() -> None:
    """A validation error after a file was written removes that file and saves no game."""
    before = _stored()

    with pytest.raises(ValidationError):
        _save(metadata=_metadata(title=""), media=[_file("box_2d")])

    assert services.list_games().count() == 0
    assert _stored() == before


@pytest.mark.django_db
@pytest.mark.parametrize("rating", [0, 0.0, 10, 10.0, 5.55])
def test_save_game_metadata_accepts_rating_boundaries(rating: float) -> None:
    """A community rating of 0 and 10 (and a value in between) is accepted."""
    game_id = _save(metadata=_metadata(community_rating=rating), media=[])

    stored = services.get_game_detail(game_id).community_rating

    assert stored is not None
    assert abs(stored - rating) <= 0.05


@pytest.mark.django_db
@pytest.mark.parametrize("rating", [-1, -0.1, 11, 10.1])
def test_save_game_metadata_rejects_rating_out_of_range(rating: float) -> None:
    """A community rating below 0 or above 10 raises ValidationError and saves nothing."""
    with pytest.raises(ValidationError):
        _save(metadata=_metadata(community_rating=rating), media=[])

    assert services.list_games().count() == 0


@pytest.mark.django_db
def test_save_game_metadata_without_rating_or_date() -> None:
    """A game without rating and release date is accepted."""
    game_id = _save(metadata=_metadata(community_rating=None, release_date=None), media=[])

    detail = services.get_game_detail(game_id)

    assert detail.community_rating is None
    assert detail.release_date is None


def _names(detail: services.GameDetail, *kinds: str) -> set[str]:
    """Return the storage names of the cover and of the media of the given kinds."""
    names = {_name(detail.image_url)} if detail.image_url else set()
    names |= {_name(url) for kind in kinds for url in detail.media.get(kind, [])}
    return names


@pytest.mark.django_db
def test_save_game_metadata_refresh_replaces_only_the_given_kinds(
    django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
) -> None:
    """A refresh replaces the cover and the kinds in the list; absent kinds keep rows and files."""
    game_id = _save(
        metadata=_metadata(), media=[_file("box_2d"), _file("screenshot"), _file("fanart")]
    )
    old = services.get_game_detail(game_id)
    old_cover, old_shot = _names(old), _names(old, "screenshot") - _names(old)
    old_fanart = _names(old, "fanart") - _names(old)
    assert len(old_cover | old_shot | old_fanart) == 3

    with django_capture_on_commit_callbacks(execute=True):
        same_id = _save(
            metadata=_metadata(), media=[_file("box_2d", "jpg"), _file("screenshot", "jpg")]
        )

    new = services.get_game_detail(same_id)
    new_cover, new_shot = _names(new), _names(new, "screenshot") - _names(new)
    assert same_id == game_id
    assert set(new.media) == {"screenshot", "fanart"}
    assert _names(new, "fanart") - new_cover == old_fanart
    assert new_cover.isdisjoint(old_cover)
    assert new_shot.isdisjoint(old_shot)
    assert not any(default_storage.exists(name) for name in old_cover | old_shot)
    assert all(default_storage.exists(name) for name in new_cover | new_shot | old_fanart)


@pytest.mark.django_db
def test_save_game_metadata_old_files_are_deleted_only_on_commit(
    django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
) -> None:
    """The replaced files stay on disk until the transaction commits."""
    game_id = _save(metadata=_metadata(), media=[_file("box_2d"), _file("screenshot")])
    old = _names(services.get_game_detail(game_id), "screenshot")

    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        _save(metadata=_metadata(), media=[_file("box_2d"), _file("screenshot")])

    assert len(callbacks) == 1
    assert all(default_storage.exists(name) for name in old)
    callbacks[0]()
    assert not any(default_storage.exists(name) for name in old)


@pytest.mark.django_db
def test_save_game_metadata_rolled_back_refresh_keeps_the_old_files(
    django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
) -> None:
    """Inside an outer transaction that rolls back, the old files are never deleted."""
    game_id = _save(metadata=_metadata(), media=[_file("box_2d"), _file("screenshot")])
    before = services.get_game_detail(game_id)

    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        with pytest.raises(RuntimeError), transaction.atomic():
            _save(
                metadata=_metadata(title="Changé"),
                media=[_file("box_2d", "jpg"), _file("screenshot", "jpg")],
            )
            raise RuntimeError("roll back")

    assert callbacks == []
    assert services.get_game_detail(game_id) == before
    assert all(default_storage.exists(name) for name in _names(before, "screenshot"))


@pytest.mark.django_db
def test_find_games_by_screenscraper_ids_one_query_and_missing_absent(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    """Known ids map to their local game id in one query; unknown ids are absent."""
    first = _save(metadata=_metadata(), media=[])
    second = _save(metadata=_metadata(screenscraper_id=4), media=[])
    services.create_game(title="Manuel", platform="PC")

    with django_assert_num_queries(1):
        found = services.find_games_by_screenscraper_ids(screenscraper_ids=[3, 4, 999, 3])

    assert found == {3: first, 4: second}


@pytest.mark.django_db
def test_save_game_metadata_returns_the_game_id_and_exactly_the_new_files() -> None:
    """SavedGame lists the cover and every media file written, and nothing else."""
    saved = services.save_game_metadata(
        metadata=_metadata(),
        media=[_file("box_2d"), _file("screenshot"), _file("screenshot", "jpg"), _file("fanart")],
    )

    detail = services.get_game_detail(saved.game_id)
    assert saved.game_id == services.find_game_by_screenscraper_id(screenscraper_id=3)
    assert set(saved.new_files) == _names(detail, "screenshot", "fanart")
    assert len(saved.new_files) == 4
    assert all(default_storage.exists(name) for name in saved.new_files)


@pytest.mark.django_db
def test_save_game_metadata_new_files_exclude_kept_and_old_files() -> None:
    """A refresh lists only the files it just wrote, not the kept or the replaced ones."""
    first = services.save_game_metadata(
        metadata=_metadata(), media=[_file("box_2d"), _file("screenshot"), _file("fanart")]
    )

    second = services.save_game_metadata(metadata=_metadata(), media=[_file("screenshot")])

    detail = services.get_game_detail(second.game_id)
    assert len(second.new_files) == 1
    assert set(second.new_files).isdisjoint(first.new_files)
    assert second.new_files[0] in _names(detail, "screenshot")


@pytest.mark.django_db
def test_save_game_metadata_without_media_lists_no_new_file() -> None:
    """Saving metadata alone writes no file."""
    saved = services.save_game_metadata(metadata=_metadata(), media=[])

    assert saved.new_files == ()


@pytest.mark.django_db
def test_delete_stored_files_removes_them_and_ignores_a_missing_name() -> None:
    """delete_stored_files deletes the given names and does not fail on a name that is gone."""
    saved = services.save_game_metadata(
        metadata=_metadata(), media=[_file("box_2d"), _file("screenshot")]
    )
    assert all(default_storage.exists(name) for name in saved.new_files)

    services.delete_stored_files(names=[*saved.new_files, "games/media/absent.png"])

    assert not any(default_storage.exists(name) for name in saved.new_files)
    services.delete_stored_files(names=saved.new_files)
    services.delete_stored_files(names=[])


@pytest.mark.django_db
def test_save_game_metadata_refresh_survives_a_failing_old_file_deletion(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
) -> None:
    """A storage error on a replaced file is logged by name and breaks nothing."""
    first = services.save_game_metadata(
        metadata=_metadata(), media=[_file("box_2d"), _file("screenshot")]
    )
    old_names = set(first.new_files)
    original_delete = default_storage.delete

    def flaky_delete(name: str) -> None:
        """Fail for the replaced files, delete the others."""
        if name in old_names:
            raise OSError(f"disk error on http://example.test/{name}")
        original_delete(name)

    monkeypatch.setattr(default_storage, "delete", flaky_delete)
    caplog.set_level(logging.WARNING, logger="modules.games.services")

    with django_capture_on_commit_callbacks(execute=True):
        second = services.save_game_metadata(
            metadata=_metadata(title="Sonic 2"),
            media=[_file("box_2d", "jpg"), _file("screenshot", "jpg")],
        )

    detail = services.get_game_detail(second.game_id)
    assert second.game_id == first.game_id
    assert detail.title == "Sonic 2"
    assert set(second.new_files).isdisjoint(old_names)
    assert all(default_storage.exists(name) for name in second.new_files)
    assert _names(detail, "screenshot") <= set(second.new_files)
    assert all(default_storage.exists(name) for name in old_names)
    messages = [record.getMessage() for record in caplog.records]
    assert len(messages) == len(old_names)
    for message in messages:
        assert message.startswith("Could not delete stored file ")
        assert "http" not in message
        assert "disk error" not in message
    assert {message.removeprefix("Could not delete stored file ") for message in messages} == (
        old_names
    )


@pytest.mark.django_db
def test_delete_stored_files_survives_a_storage_error_and_tries_the_next(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A failing delete is logged by name only; the following names are still deleted."""
    saved = services.save_game_metadata(
        metadata=_metadata(), media=[_file("box_2d"), _file("screenshot")]
    )
    first, second = saved.new_files
    tried: list[str] = []
    original_delete = default_storage.delete

    def flaky_delete(name: str) -> None:
        """Fail on the first name, delete the others."""
        tried.append(name)
        if name == first:
            raise OSError(f"disk error on http://example.test/{name}")
        original_delete(name)

    monkeypatch.setattr(default_storage, "delete", flaky_delete)
    caplog.set_level(logging.WARNING, logger="modules.games.services")

    services.delete_stored_files(names=[first, second])

    assert tried == [first, second]
    assert default_storage.exists(first)
    assert not default_storage.exists(second)
    messages = [record.getMessage() for record in caplog.records]
    assert messages == [f"Could not delete stored file {first}"]
    assert "http" not in messages[0]
    assert "disk error" not in messages[0]


@pytest.mark.django_db
def test_find_games_by_screenscraper_ids_empty() -> None:
    """No ids give an empty mapping."""
    assert services.find_games_by_screenscraper_ids(screenscraper_ids=[]) == {}


@pytest.mark.django_db
def test_save_game_metadata_truncates_overlong_text_fields() -> None:
    """title, platform, publisher, developer and players are cut to their max length."""
    game_id = _save(
        metadata=_metadata(
            title="t" * 300,
            platform="p" * 150,
            publisher="u" * 250,
            developer="d" * 250,
            players="9" * 80,
        ),
        media=[],
    )

    detail = services.get_game_detail(game_id)

    assert len(detail.title) == 200
    assert len(detail.platform) == 100
    assert len(detail.publisher) == 200
    assert len(detail.developer) == 200
    assert len(detail.players) == 50


@pytest.mark.django_db
def test_save_game_metadata_keeps_text_at_exactly_max_length() -> None:
    """A text exactly at the limit is stored whole."""
    game_id = _save(metadata=_metadata(title="t" * 200), media=[])

    assert services.get_game_detail(game_id).title == "t" * 200


@pytest.mark.django_db
def test_save_game_metadata_empty_media_keeps_existing_media() -> None:
    """A refresh with an empty media list leaves the cover and media untouched."""
    game_id = _save(metadata=_metadata(), media=[_file("box_2d"), _file("screenshot")])
    before = services.get_game_detail(game_id)

    _save(metadata=_metadata(title="Sonic 2"), media=[])

    after = services.get_game_detail(game_id)
    assert after.title == "Sonic 2"
    assert after.image_url == before.image_url
    assert after.media == before.media
    assert default_storage.exists(_name(after.media["screenshot"][0]))
    assert default_storage.exists(_name(after.image_url or ""))


# find_game_by_screenscraper_id


@pytest.mark.django_db
def test_find_game_by_screenscraper_id_found() -> None:
    """The local id of an imported game is returned."""
    game_id = _save(metadata=_metadata(), media=[])

    assert services.find_game_by_screenscraper_id(screenscraper_id=3) == game_id


@pytest.mark.django_db
def test_find_game_by_screenscraper_id_missing_returns_none() -> None:
    """An unknown ScreenScraper id gives None."""
    _save(metadata=_metadata(), media=[])

    assert services.find_game_by_screenscraper_id(screenscraper_id=999) is None


@pytest.mark.django_db
def test_find_game_by_screenscraper_id_ignores_manual_games() -> None:
    """A game created by hand has no ScreenScraper id and is never matched."""
    services.create_game(title="Manuel", platform="PC")

    assert services.find_game_by_screenscraper_id(screenscraper_id=1) is None


# get_game_detail


@pytest.mark.django_db
def test_get_game_detail_unknown_raises() -> None:
    """An unknown game id raises GameNotFoundError."""
    with pytest.raises(services.GameNotFoundError):
        services.get_game_detail(999999)


@pytest.mark.django_db
def test_get_game_detail_manual_game_has_no_media() -> None:
    """A hand-made game has empty metadata, no ScreenScraper id and no media."""
    game = services.create_game(title="Manuel", platform="PC")

    detail = services.get_game_detail(game.pk)

    assert detail.screenscraper_id is None
    assert detail.screenscraper_system_id is None
    assert detail.release_date is None
    assert detail.community_rating is None
    assert detail.synopsis == ""
    assert detail.media == {}
    assert detail.image_url is None


@pytest.mark.django_db
def test_get_game_detail_media_urls_are_local_only() -> None:
    """Every URL of a detail is a local /media/ path, never a remote one."""
    game_id = _save(
        metadata=_metadata(),
        media=[_file("box_2d"), _file("box_3d"), _file("screenshot"), _file("wheel")],
    )

    detail = services.get_game_detail(game_id)

    urls = [detail.image_url, *(url for urls in detail.media.values() for url in urls)]
    assert len(urls) == 4
    for url in urls:
        assert url is not None
        assert url.startswith("/media/")
        assert "://" not in url
        assert "screenscraper" not in url


# GameSummary


@pytest.mark.django_db
def test_game_summary_has_release_year_and_box_3d_url() -> None:
    """A summary carries the release year and the first box_3d URL."""
    game_id = _save(
        metadata=_metadata(), media=[_file("box_3d"), _file("box_3d", "jpg"), _file("wheel")]
    )

    summary = services.get_game_summaries([game_id])[game_id]

    assert summary.release_year == 1991
    assert summary.box_3d_url is not None
    assert summary.box_3d_url.startswith("/media/games/media/")
    assert summary.box_3d_url.endswith(".png")


@pytest.mark.django_db
def test_game_summary_without_date_or_box_3d() -> None:
    """A summary without release date and box_3d has None for both."""
    game = services.create_game(title="Manuel", platform="PC")

    summary = services.get_game_summaries([game.pk])[game.pk]

    assert summary.release_year is None
    assert summary.box_3d_url is None


@pytest.mark.django_db
def test_game_summaries_box_3d_belongs_to_each_game() -> None:
    """Each game gets its own box_3d URL, and a game without one gets None."""
    first = _save(metadata=_metadata(), media=[_file("box_3d")])
    second = _save(
        metadata=_metadata(screenscraper_id=4, title="Autre"), media=[_file("box_3d", "jpg")]
    )
    third = _save(metadata=_metadata(screenscraper_id=5, title="Nu"), media=[])

    summaries = services.get_game_summaries([first, second, third])

    assert summaries[first].box_3d_url != summaries[second].box_3d_url
    assert (summaries[first].box_3d_url or "").endswith(".png")
    assert (summaries[second].box_3d_url or "").endswith(".jpg")
    assert summaries[third].box_3d_url is None
