"""Public API of the games module. Other modules go through here, never through models.py."""

from collections.abc import Iterable
from dataclasses import dataclass

from django.db.models import QuerySet

from modules.games.models import Game


@dataclass(frozen=True, slots=True)
class GameSummary:
    """Read-only view of a game, exposed to other modules."""

    id: int
    title: str
    platform: str
    image_url: str | None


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


def get_game_summaries(game_ids: Iterable[int]) -> dict[int, GameSummary]:
    """Return read-only summaries of the given games, keyed by id."""
    return {
        game.pk: GameSummary(
            id=game.pk,
            title=game.title,
            platform=game.platform,
            image_url=game.image.url if game.image else None,
        )
        for game in Game.objects.filter(pk__in=set(game_ids))
    }


def list_platforms() -> list[str]:
    """Return the distinct platforms of all games, sorted."""
    return sorted(Game.objects.order_by().values_list("platform", flat=True).distinct())


def game_ids_for_platform(*, platform: str) -> list[int]:
    """Return the ids of the games on the given platform."""
    return list(Game.objects.filter(platform=platform).values_list("pk", flat=True))
