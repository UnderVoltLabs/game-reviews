"""Public API of the tags module. Other modules go through here, never through models.py."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from django.db import transaction
from django.db.models import Count
from django.utils.text import slugify

from config.i18n import localized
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
    summaries = [
        TagSummary(name=localized(tag.name, tag.name_en), slug=tag.slug, game_count=tag.game_count)
        for tag in Tag.objects.annotate(game_count=Count("games"))
    ]
    return sorted(summaries, key=lambda t: t.name.casefold())


def game_ids_by_tag() -> dict[str, list[int]]:
    """Return each tag slug mapped to the ids of its games, in one query."""
    result: dict[str, list[int]] = defaultdict(list)
    for slug, game_id in Tag.games.through.objects.values_list("tag__slug", "game_id"):
        result[slug].append(game_id)
    return dict(result)


def tag_detail(*, slug: str) -> TagDetail:
    """Return a tag with its games ordered by title, or raise TagNotFoundError."""
    tag = _get_tag(slug)
    summaries = games_services.get_game_summaries(tag.games.values_list("pk", flat=True))
    games = sorted(summaries.values(), key=lambda game: game.title.lower())
    return TagDetail(name=localized(tag.name, tag.name_en), slug=tag.slug, games=games)


def add_game_to_tag(*, slug: str, game_id: int) -> None:
    """Attach a game to a tag, validating both exist."""
    tag = _get_tag(slug)
    game = games_services.get_game(game_id)
    tag.games.add(game.pk)


def set_game_genres(
    *, game_id: int, names: list[str], english_names: Mapping[str, str] | None = None
) -> None:
    """Find or create a tag per name, fill missing English names, link the game; never unlinks."""
    game = games_services.get_game(game_id)
    max_len = Tag._meta.get_field("name").max_length or 50
    cleaned: dict[str, str] = {}
    for raw in names:
        name = raw.strip()[:max_len].strip()
        if name:
            cleaned.setdefault(name.casefold(), name)
    with transaction.atomic():
        tags = [_find_or_create_tag(name) for name in cleaned.values()]
        _fill_english_names(tags, english_names or {})
        tag_ids = [tag.pk for tag in tags]
        Tag.games.through.objects.bulk_create(
            [Tag.games.through(tag_id=tag_id, game_id=game.pk) for tag_id in tag_ids],
            ignore_conflicts=True,
        )


def tags_for_games(game_ids: Iterable[int]) -> dict[int, list[TagSummary]]:
    """Return each requested game id mapped to its tags sorted by name."""
    ids = list(dict.fromkeys(game_ids))
    result: dict[int, list[TagSummary]] = {game_id: [] for game_id in ids}
    if not ids:
        return result
    links = Tag.games.through.objects.filter(game_id__in=ids).values_list("game_id", "tag_id")
    by_tag: dict[int, list[int]] = defaultdict(list)
    for game_id, tag_id in links:
        by_tag[tag_id].append(game_id)
    tags = Tag.objects.filter(pk__in=by_tag).annotate(game_count=Count("games"))
    for tag in tags:
        summary = TagSummary(
            name=localized(tag.name, tag.name_en), slug=tag.slug, game_count=tag.game_count
        )
        for game_id in by_tag[tag.pk]:
            result[game_id].append(summary)
    for summaries in result.values():
        summaries.sort(key=lambda t: t.name.lower())
    return result


def _fill_english_names(tags: list[Tag], english_names: Mapping[str, str]) -> None:
    """Store the English name of each tag that has none yet, never overwriting one."""
    name_len = Tag._meta.get_field("name").max_length or 50
    by_name = {
        name.strip()[:name_len].strip().casefold(): english.strip()
        for name, english in english_names.items()
    }
    max_len = Tag._meta.get_field("name_en").max_length or 50
    for tag in tags:
        english = by_name.get(tag.name.casefold(), "")[:max_len].strip()
        if english and not tag.name_en:
            tag.name_en = english
            tag.full_clean()
            tag.save(update_fields=["name_en"])


def _find_or_create_tag(name: str) -> Tag:
    """Return the tag matching name (case-insensitive) or its slug, creating it if absent."""
    base = slugify(name) or "genre"
    existing = (
        Tag.objects.filter(name__iexact=name).first() or Tag.objects.filter(slug=base).first()
    )
    if existing:
        return existing
    slug, suffix = base, 2
    while Tag.objects.filter(slug=slug).exists():
        slug = f"{base}-{suffix}"
        suffix += 1
    tag = Tag(name=name, slug=slug)
    tag.full_clean()
    tag.save()
    return tag


def _get_tag(slug: str) -> Tag:
    """Return a tag, or raise TagNotFoundError."""
    try:
        return Tag.objects.get(slug=slug)
    except Tag.DoesNotExist as exc:
        raise TagNotFoundError(slug) from exc
