"""Public API of the catalog module: search and one-shot import from ScreenScraper."""

import logging
import tempfile
from dataclasses import dataclass
from pathlib import Path

from django.db import transaction

from modules.catalog.client import (
    MIN_TIME_LEFT,
    ByteBudget,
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


def _download_one(
    client: ScreenScraperClient, media: MediaRef, directory: Path, budget: ByteBudget
) -> MediaFile | None:
    """Download a media, retrying with its fallback URL (e.g. plain video); None on failure."""
    for url in (media.url, media.fallback_url):
        if url is None:
            continue
        try:
            return client.download_media(url, kind=media.kind, directory=directory, budget=budget)
        except MediaDownloadError as exc:
            logger.warning("Skipped %s media %s: %s", media.kind, safe_url(url), exc.message)
    return None


def _download_all(
    client: ScreenScraperClient,
    medias: tuple[MediaRef, ...],
    directory: Path,
    budget: ByteBudget,
) -> list[MediaFile]:
    """Download every media, skipping (and logging) failures; stop at the import deadline."""
    files: list[MediaFile] = []
    for media in medias:
        if budget.seconds_left() < MIN_TIME_LEFT:
            logger.warning("Import deadline reached: remaining media skipped")
            break
        downloaded = _download_one(client, media, directory, budget)
        if downloaded is not None:
            files.append(downloaded)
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
                    ),
                    media=files,
                )
                if info.genres:
                    tags_services.set_game_genres(game_id=saved.game_id, names=list(info.genres))
        except Exception:
            if saved is not None:
                games_services.delete_stored_files(names=saved.new_files)
            raise
    return saved.game_id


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
