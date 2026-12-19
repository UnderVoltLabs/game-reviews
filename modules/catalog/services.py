"""Public API of the catalog module: search and one-shot import from ScreenScraper."""

import logging
import tempfile
from dataclasses import dataclass
from pathlib import Path

from django.db import transaction

from modules.catalog.client import (
    MIN_TIME_LEFT,
    ByteBudget,
    IncompleteImportError,
    MediaDownloadError,
    ScreenScraperClient,
    ScreenScraperError,
    make_thumbnail,
    safe_url,
)
from modules.catalog.client import is_enabled as client_enabled
from modules.catalog.parsing import MediaRef, SearchResult, SystemInfo
from modules.games import services as games_services
from modules.games.services import GameMetadata, MediaFile, SavedGame
from modules.tags import services as tags_services

logger = logging.getLogger(__name__)

THUMBNAIL_LIMIT = 10
PNG_SIGNATURE = b"\x89PNG"


@dataclass(frozen=True, slots=True)
class ResultRow:
    """A search result with its local status."""

    result: SearchResult
    existing_id: int | None
    has_thumbnail: bool


@dataclass(frozen=True, slots=True)
class SearchPage:
    """Everything the search page needs."""

    systems: list[SystemInfo]
    rows: list[ResultRow]
    searched: bool


@dataclass(frozen=True, slots=True)
class Thumbnail:
    """A small cover image."""

    content: bytes
    content_type: str


def is_enabled() -> bool:
    """Return True when the SCREENSCRAPER_* settings are filled in."""
    return client_enabled()


def list_systems(*, client: ScreenScraperClient | None = None) -> list[SystemInfo]:
    """Return the ScreenScraper systems (cached)."""
    return (client or ScreenScraperClient()).list_systems()


def search(
    *,
    name: str | None,
    system_id: int | None,
    client: ScreenScraperClient | None = None,
) -> SearchPage:
    """List systems and, when a name is given, the matching games with their local status."""
    client = client or ScreenScraperClient()
    systems = client.list_systems()
    if not name:
        return SearchPage(systems=systems, rows=[], searched=False)
    results = client.search_games(name=name, system_id=system_id)
    existing = games_services.find_games_by_screenscraper_ids(
        screenscraper_ids=[result.id for result in results]
    )
    rows = [
        ResultRow(
            result=result,
            existing_id=existing.get(result.id),
            has_thumbnail=index < THUMBNAIL_LIMIT and bool(result.cover_url and result.system_id),
        )
        for index, result in enumerate(results)
    ]
    return SearchPage(systems=systems, rows=rows, searched=True)


def thumbnail(
    *, game_id: int, system_id: int, client: ScreenScraperClient | None = None
) -> Thumbnail | None:
    """Return a small re-encoded cover, or None when the game has no cover."""
    content = make_thumbnail(
        client=client or ScreenScraperClient(), game_id=game_id, system_id=system_id
    )
    if content is None:
        return None
    content_type = "image/png" if content.startswith(PNG_SIGNATURE) else "image/webp"
    return Thumbnail(content=content, content_type=content_type)


KIND_LABELS = {
    "box_2d": "jaquette",
    "box_3d": "boîtier 3D",
    "wheel": "logo",
    "screenshot": "capture d'écran",
    "title_screen": "écran titre",
    "fanart": "fan art",
    "support": "support",
    "video": "vidéo",
    "manual": "manuel",
}
MAX_ATTEMPTS = 3
BACKOFF_SECONDS = (2.0, 4.0)
DEADLINE_REASON = "délai dépassé"


def _attempt_url(
    client: ScreenScraperClient, media: MediaRef, url: str, directory: Path, budget: ByteBudget
) -> MediaFile | str:
    """Try one URL up to 3 times (transient failures only); return the file or a failure reason."""
    reason = DEADLINE_REASON
    for attempt in range(1, MAX_ATTEMPTS + 1):
        if budget.seconds_left() < MIN_TIME_LEFT:
            return DEADLINE_REASON
        try:
            return client.download_media(url, kind=media.kind, directory=directory, budget=budget)
        except MediaDownloadError as exc:
            reason = exc.reason
            logger.warning(
                "Media attempt %d/%d failed: %s %s (%s)",
                attempt,
                MAX_ATTEMPTS,
                media.kind,
                safe_url(url),
                exc.reason,
            )
            if not exc.transient or attempt == MAX_ATTEMPTS:
                return reason
            client.pause(min(BACKOFF_SECONDS[attempt - 1], budget.seconds_left()))
    return reason


def _download_one(
    client: ScreenScraperClient, media: MediaRef, directory: Path, budget: ByteBudget
) -> MediaFile | str:
    """Download a media (then its fallback URL if any); return the file or a failure reason."""
    result = _attempt_url(client, media, media.url, directory, budget)
    if isinstance(result, MediaFile) or media.fallback_url is None:
        return result
    if budget.seconds_left() < MIN_TIME_LEFT:
        return result
    fallback = _attempt_url(client, media, media.fallback_url, directory, budget)
    return fallback if isinstance(fallback, MediaFile) else result


def _download_all(
    client: ScreenScraperClient,
    medias: tuple[MediaRef, ...],
    directory: Path,
    budget: ByteBudget,
) -> list[MediaFile]:
    """Download every media; raise IncompleteImportError (before any save) if one is missing."""
    files: list[MediaFile] = []
    failures: list[tuple[str, str]] = []
    for index, media in enumerate(medias):
        result = _download_one(client, media, directory, budget)
        if isinstance(result, MediaFile):
            files.append(result)
            continue
        failures.append((media.kind, result))
        if result == DEADLINE_REASON:
            logger.warning("Import deadline reached: stopping media downloads")
            failures.extend((later.kind, DEADLINE_REASON) for later in medias[index + 1 :])
            break
    if failures:
        details = ", ".join(
            f"{KIND_LABELS.get(kind, kind)} ({reason})" for kind, reason in failures
        )
        raise IncompleteImportError(
            f"Import annulé : médias non récupérés : {details}. Rien n'a été modifié, réessayez."
        )
    return files


def import_game(
    *,
    screenscraper_id: int,
    system_id: int | None,
    client: ScreenScraperClient | None = None,
    fresh: bool = False,
) -> int:
    """Fetch a game once from ScreenScraper, store it with media and genres; return its id."""
    budget = ByteBudget()  # its deadline covers the whole import, API lookup included
    client = client or ScreenScraperClient()
    info = client.get_game(
        game_id=screenscraper_id, system_id=system_id, fresh=fresh, budget=budget
    )
    with tempfile.TemporaryDirectory(prefix="ss-import-") as tmp:
        files = _download_all(client, info.medias, Path(tmp), budget)
        saved: SavedGame | None = None
        try:
            with transaction.atomic():
                saved = games_services.save_game_metadata(
                    metadata=GameMetadata(
                        screenscraper_id=info.id,
                        screenscraper_system_id=info.system_id or system_id,
                        title=info.title,
                        platform=info.system_name,
                        release_date=info.release_date,
                        publisher=info.publisher,
                        developer=info.developer,
                        players=info.players,
                        synopsis=info.synopsis,
                        community_rating=info.rating,
                        synopsis_en=info.synopsis_en,
                    ),
                    media=files,
                )
                if info.genres:
                    tags_services.set_game_genres(
                        game_id=saved.game_id,
                        names=list(info.genres),
                        english_names=dict(info.genres_en),
                    )
        except Exception:
            if saved is not None:
                games_services.delete_stored_files(names=saved.new_files)
            raise
    return saved.game_id


@dataclass(frozen=True, slots=True)
class EnglishTexts:
    """What fill_english_texts found and stored for one game."""

    synopsis_stored: bool
    has_english_synopsis: bool
    genre_count: int


def fill_english_texts(*, game_id: int, client: ScreenScraperClient | None = None) -> EnglishTexts:
    """Fetch only a game's texts (no media) and fill its missing English synopsis and genres."""
    detail = games_services.get_game_detail(game_id)
    if detail.screenscraper_id is None:
        raise ScreenScraperError(
            "Ce jeu n'a pas été importé depuis ScreenScraper : rien à actualiser."
        )
    client = client or ScreenScraperClient()
    # fresh: a cached GameInfo may predate the English fields.
    info = client.get_game(
        game_id=detail.screenscraper_id, system_id=detail.screenscraper_system_id, fresh=True
    )
    with transaction.atomic():
        stored = games_services.set_english_synopsis(game_id=game_id, synopsis_en=info.synopsis_en)
        if info.genres:
            tags_services.set_game_genres(
                game_id=game_id, names=list(info.genres), english_names=dict(info.genres_en)
            )
    return EnglishTexts(
        synopsis_stored=stored,
        has_english_synopsis=bool(info.synopsis_en),
        genre_count=len(info.genres_en),
    )


def refresh_game(*, game_id: int, client: ScreenScraperClient | None = None) -> int:
    """Re-import an existing game from ScreenScraper, bypassing the cache (same local id)."""
    detail = games_services.get_game_detail(game_id)
    if detail.screenscraper_id is None:
        raise ScreenScraperError(
            "Ce jeu n'a pas été importé depuis ScreenScraper : rien à actualiser."
        )
    return import_game(
        screenscraper_id=detail.screenscraper_id,
        system_id=detail.screenscraper_system_id,
        client=client,
        fresh=True,
    )
