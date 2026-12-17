"""API publique du module games. Les autres modules passent par ici, jamais par models.py."""

from collections.abc import Iterable
from dataclasses import dataclass

from django.db.models import QuerySet

from modules.games.models import Game


@dataclass(frozen=True, slots=True)
class GameSummary:
    """Vue en lecture seule d'un jeu, exposée aux autres modules."""

    id: int
    title: str
    platform: str
    image_url: str | None


class GameNotFoundError(Exception):
    """Aucun jeu ne correspond à l'identifiant demandé."""


def create_game(*, title: str, platform: str) -> Game:
    game = Game(title=title, platform=platform)
    game.full_clean()
    game.save()
    return game


def get_game(game_id: int) -> Game:
    try:
        return Game.objects.get(pk=game_id)
    except Game.DoesNotExist as exc:
        raise GameNotFoundError(game_id) from exc


def list_games() -> QuerySet[Game]:
    return Game.objects.all()


def get_game_summaries(game_ids: Iterable[int]) -> dict[int, GameSummary]:
    return {
        game.pk: GameSummary(
            id=game.pk,
            title=game.title,
            platform=game.platform,
            image_url=game.image.url if game.image else None,
        )
        for game in Game.objects.filter(pk__in=set(game_ids))
    }
