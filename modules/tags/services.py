"""Public API of the tags module. Other modules go through here, never through models.py."""

from dataclasses import dataclass

from django.db.models import Count

from modules.games import services as games_services
from modules.games.services import GameSummary
from modules.tags.models import Tag


@dataclass(frozen=True, slots=True)
class TagSummary:
    """Read-only view of a tag, exposed to other modules."""

    name: str
    slug: str
    game_count: int


@dataclass(frozen=True, slots=True)
class TagDetail:
    """Read-only view of a tag with its games."""

    name: str
    slug: str
    games: list[GameSummary]


class TagNotFoundError(Exception):
    """No tag matches the requested slug."""


def create_tag(*, name: str, slug: str) -> Tag:
    """Validate and save a new tag."""
    tag = Tag(name=name, slug=slug)
    tag.full_clean()
    tag.save()
    return tag


def list_tags() -> list[TagSummary]:
    """Return all tags with their game count, ordered by name."""
    return [
        TagSummary(name=tag.name, slug=tag.slug, game_count=tag.game_count)
        for tag in Tag.objects.annotate(game_count=Count("games"))
    ]


def tag_detail(*, slug: str) -> TagDetail:
    """Return a tag with its games ordered by title, or raise TagNotFoundError."""
    tag = _get_tag(slug)
    summaries = games_services.get_game_summaries(tag.games.values_list("pk", flat=True))
    games = sorted(summaries.values(), key=lambda game: game.title.lower())
    return TagDetail(name=tag.name, slug=tag.slug, games=games)


def add_game_to_tag(*, slug: str, game_id: int) -> None:
    """Attach a game to a tag, validating both exist."""
    tag = _get_tag(slug)
    game = games_services.get_game(game_id)
    tag.games.add(game.pk)


def _get_tag(slug: str) -> Tag:
    """Return a tag, or raise TagNotFoundError."""
    try:
        return Tag.objects.get(slug=slug)
    except Tag.DoesNotExist as exc:
        raise TagNotFoundError(slug) from exc
