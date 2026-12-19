import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from django.core.files.base import File
from django.core.files.storage import Storage, default_storage
from django.db import transaction
from django.db.models import QuerySet

from modules.games.models import Game, GameMedia

logger = logging.getLogger(__name__)

MEDIA_KINDS: tuple[str, ...] = (
    "box_3d",
    "wheel",
    "screenshot",
    "title_screen",
    "fanart",
    "support",
    "video",
    "manual",
)
COVER_KIND = "box_2d"
_IMAGE_EXTENSIONS = frozenset({"png", "jpg", "webp"})
ALLOWED_EXTENSIONS: dict[str, frozenset[str]] = {
    COVER_KIND: _IMAGE_EXTENSIONS,
    **{kind: _IMAGE_EXTENSIONS for kind in MEDIA_KINDS},
    "video": frozenset({"mp4"}),
    "manual": frozenset({"pdf"}),
}


@dataclass(frozen=True, slots=True)
class MediaFile:
    """A validated media file, already on disk in a temp file owned by the caller."""

    kind: str
    path: Path
    extension: str


@dataclass(frozen=True, slots=True)
class GameMetadata:
    """Metadata of a game fetched from an external catalog."""

    screenscraper_id: int
    screenscraper_system_id: int | None
    title: str
    platform: str
    release_date: date | None
    publisher: str
    developer: str
    players: str
    synopsis: str
    community_rating: float | None
    synopsis_en: str = ""


@dataclass(frozen=True, slots=True)
class SavedGame:
    """Result of saving a game: its id and the storage names of the files just written."""

    game_id: int
    new_files: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GameSummary:
    """Read-only view of a game, exposed to other modules."""

    id: int
    title: str
    platform: str
    image_url: str | None
    release_year: int | None = None
    box_3d_url: str | None = None


@dataclass(frozen=True, slots=True)
class GameDetail:
    """Full local metadata of a game, exposed to other modules."""

    id: int
    title: str
    platform: str
    image_url: str | None
    release_date: date | None
    publisher: str
    developer: str
    players: str
    synopsis: str
    community_rating: float | None
    screenscraper_id: int | None
    screenscraper_system_id: int | None
    media: dict[str, list[str]]
    synopsis_en: str = ""


class GameNotFoundError(Exception):
    """No game matches the requested id."""


def create_game(*, title: str, platform: str) -> Game:
    """Validate and save a new game."""
    game = Game(title=title, platform=platform)
    game.full_clean()
    game.save()
    return game


def get_game(game_id: int) -> Game:
    """Return a game, or raise GameNotFoundError."""
    try:
        return Game.objects.get(pk=game_id)
    except Game.DoesNotExist as exc:
        raise GameNotFoundError(game_id) from exc


def list_games() -> QuerySet[Game]:
    """Return all games, ordered by title."""
    return Game.objects.all()


def _first_box_3d_urls(game_ids: set[int]) -> dict[int, str]:
    """Return the first box_3d media URL of each game, in one query."""
    urls: dict[int, str] = {}
    rows = GameMedia.objects.filter(game_id__in=game_ids, kind="box_3d")
    for media in rows.order_by("position", "pk"):
        urls.setdefault(media.game_id, media.file.url)
    return urls


def get_game_summaries(game_ids: Iterable[int]) -> dict[int, GameSummary]:
    """Return read-only summaries of the given games, keyed by id."""
    ids = set(game_ids)
    box_urls = _first_box_3d_urls(ids)
    return {
        game.pk: GameSummary(
            id=game.pk,
            title=game.title,
            platform=game.platform,
            image_url=game.image.url if game.image else None,
            release_year=game.release_date.year if game.release_date else None,
            box_3d_url=box_urls.get(game.pk),
        )
        for game in Game.objects.filter(pk__in=ids)
    }


def get_game_detail(game_id: int) -> GameDetail:
    """Return the full local metadata of a game, or raise GameNotFoundError."""
    game = get_game(game_id)
    media: dict[str, list[str]] = {}
    for item in game.media.all():
        media.setdefault(item.kind, []).append(item.file.url)
    return GameDetail(
        id=game.pk,
        title=game.title,
        platform=game.platform,
        image_url=game.image.url if game.image else None,
        release_date=game.release_date,
        publisher=game.publisher,
        developer=game.developer,
        players=game.players,
        synopsis=game.synopsis,
        community_rating=(
            float(game.community_rating) if game.community_rating is not None else None
        ),
        screenscraper_id=game.screenscraper_id,
        screenscraper_system_id=game.screenscraper_system_id,
        media=media,
        synopsis_en=game.synopsis_en,
    )


def list_platforms() -> list[str]:
    """Return the distinct platforms of all games, sorted."""
    return sorted(Game.objects.order_by().values_list("platform", flat=True).distinct())


def game_ids_for_platform(*, platform: str) -> list[int]:
    """Return the ids of the games on the given platform."""
    return list(Game.objects.filter(platform=platform).values_list("pk", flat=True))


def find_game_by_screenscraper_id(*, screenscraper_id: int) -> int | None:
    """Return the id of the game with this ScreenScraper id, if any."""
    return (
        Game.objects.filter(screenscraper_id=screenscraper_id).values_list("pk", flat=True).first()
    )


def _validate_media(media: list[MediaFile]) -> None:
    """Raise ValueError if a media has an unknown kind or a forbidden extension."""
    for item in media:
        allowed = ALLOWED_EXTENSIONS.get(item.kind)
        if allowed is None:
            raise ValueError(f"Unknown media kind: {item.kind!r}")
        if item.extension not in allowed:
            raise ValueError(f"Extension {item.extension!r} not allowed for {item.kind!r}")


def _random_name(item: MediaFile) -> str:
    """Return a random file name keeping the validated extension."""
    return f"{uuid4().hex}.{item.extension}"


def _truncate(model: type[Game], field: str, value: str) -> str:
    """Cut a text value to the max_length of the model field."""
    max_length = getattr(model._meta.get_field(field), "max_length", None)
    return value[:max_length] if max_length else value


def _delete_files(files: list[tuple[Storage, str | None]]) -> None:
    """Delete stored files, ignoring empty names; never raises, errors are logged."""
    for storage, name in files:
        if not name:
            continue
        try:
            storage.delete(name)
        except Exception:
            logger.warning("Could not delete stored file %s", name)


def save_game_metadata(*, metadata: GameMetadata, media: list[MediaFile]) -> SavedGame:
    """Create or update the game by screenscraper_id, replace its media by kind."""
    _validate_media(media)
    new_files: list[tuple[Storage, str | None]] = []
    old_files: list[tuple[Storage, str | None]] = []
    try:
        with transaction.atomic():
            game = Game.objects.select_for_update().filter(
                screenscraper_id=metadata.screenscraper_id
            ).first() or Game(screenscraper_id=metadata.screenscraper_id)
            game.screenscraper_system_id = metadata.screenscraper_system_id
            game.title = _truncate(Game, "title", metadata.title)
            game.platform = _truncate(Game, "platform", metadata.platform)
            game.release_date = metadata.release_date
            game.publisher = _truncate(Game, "publisher", metadata.publisher)
            game.developer = _truncate(Game, "developer", metadata.developer)
            game.players = _truncate(Game, "players", metadata.players)
            game.synopsis = metadata.synopsis
            # Kept when the source has none, so a refresh never wipes one typed in the admin.
            if metadata.synopsis_en:
                game.synopsis_en = metadata.synopsis_en
            game.community_rating = (
                Decimal(str(metadata.community_rating)).quantize(Decimal("0.1"))
                if metadata.community_rating is not None
                else None
            )
            cover = next((m for m in media if m.kind == COVER_KIND), None)
            if cover is not None:
                if game.image:
                    old_files.append((game.image.storage, game.image.name))
                with cover.path.open("rb") as handle:
                    game.image.save(_random_name(cover), File(handle), save=False)
                new_files.append((game.image.storage, game.image.name))
            game.full_clean()
            game.save()

            replaced_kinds = {m.kind for m in media if m.kind != COVER_KIND}
            old_media = list(game.media.filter(kind__in=replaced_kinds))
            positions: dict[str, int] = {}
            for item in media:
                if item.kind == COVER_KIND:
                    continue
                position = positions.get(item.kind, 0)
                positions[item.kind] = position + 1
                row = GameMedia(game=game, kind=item.kind, position=position)
                with item.path.open("rb") as handle:
                    row.file.save(_random_name(item), File(handle), save=False)
                new_files.append((row.file.storage, row.file.name))
                row.full_clean()
                row.save()
            for old in old_media:
                old_files.append((old.file.storage, old.file.name))
                old.delete()
            transaction.on_commit(lambda: _delete_files(old_files), robust=True)
    except Exception:
        _delete_files(new_files)
        raise
    return SavedGame(game_id=game.pk, new_files=tuple(name for _, name in new_files if name))


def delete_stored_files(*, names: Iterable[str]) -> None:
    """Delete the given names from default storage; never raises, errors are logged."""
    _delete_files([(default_storage, name) for name in names])


def list_imported_game_ids() -> list[int]:
    """Return the ids of the games imported from ScreenScraper, oldest first."""
    return list(
        Game.objects.filter(screenscraper_id__isnull=False)
        .order_by("pk")
        .values_list("pk", flat=True)
    )


def set_english_synopsis(*, game_id: int, synopsis_en: str) -> bool:
    """Store an English synopsis only where the game has none yet; return True if stored."""
    text = synopsis_en.strip()
    if not text:
        return False
    return bool(Game.objects.filter(pk=game_id, synopsis_en="").update(synopsis_en=text))


def find_games_by_screenscraper_ids(*, screenscraper_ids: Iterable[int]) -> dict[int, int]:
    """Map each known ScreenScraper id to its local game id, in one query."""
    rows = Game.objects.filter(screenscraper_id__in=set(screenscraper_ids)).values_list(
        "screenscraper_id", "pk"
    )
    return {ss_id: pk for ss_id, pk in rows if ss_id is not None}
