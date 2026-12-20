"""Genres: set_game_genres, the genre cards and pages, and the genre icon picker."""

from datetime import date

import pytest
from django.test import Client
from django.utils import translation

from modules.games import services as games_services
from modules.reviews import services as reviews_services
from modules.tags import services as tags_services
from modules.tags.templatetags.genre_icons import genre_icon

XSS = "<script>alert(1)</script>"


def _game(title: str) -> int:
    """Create a PC game and return its id."""
    return games_services.create_game(title=title, platform="PC").pk


def _scored(game_id: int, score: int, published_on: date = date(2026, 12, 1)) -> None:
    """Review a game with a single Jouabilité score, which becomes the review score."""
    reviews_services.create_review(
        game_id=game_id, scores={"jouabilite": score}, published_on=published_on
    )


def _genre(slug: str, *game_ids: int) -> None:
    """Create a genre named after its slug, holding the given games."""
    tags_services.create_tag(name=slug.capitalize(), slug=slug)
    for game_id in game_ids:
        tags_services.add_game_to_tag(slug=slug, game_id=game_id)


# set_game_genres


@pytest.mark.django_db
def test_set_game_genres_creates_slugified_tags_once() -> None:
    """Missing genres are created with a slug; names differing by case make a single tag."""
    game_id = _game("A")

    tags_services.set_game_genres(game_id=game_id, names=["Jeu de rôle", "Action", "ACTION"])

    tags = tags_services.list_tags()
    assert [(t.name, t.slug, t.game_count) for t in tags] == [
        ("Action", "action", 1),
        ("Jeu de rôle", "jeu-de-role", 1),
    ]


@pytest.mark.django_db
def test_set_game_genres_never_overwrites_an_english_name() -> None:
    """A genre's English name is filled when empty, then never replaced by a later import."""
    game_id = _game("A")
    tags_services.set_game_genres(game_id=game_id, names=["Plateforme"])
    tags_services.set_game_genres(
        game_id=game_id, names=["Plateforme"], english_names={"Plateforme": "Platformer"}
    )

    tags_services.set_game_genres(
        game_id=game_id, names=["Plateforme"], english_names={"Plateforme": "Platform"}
    )

    with translation.override("en"):
        assert [tag.name for tag in tags_services.tags_for_games([game_id])[game_id]] == [
            "Platformer"
        ]


# genre_cards and genre_page


@pytest.mark.django_db
def test_genre_cards_average_the_latest_review_of_each_game() -> None:
    """The average uses each game's latest review only; reviewed games are counted once."""
    first = _game("First")
    second = _game("Second")
    third = _game("Third")
    _scored(first, 2, date(2026, 1, 1))
    _scored(first, 7, date(2026, 6, 1))
    _scored(second, 10, date(2026, 1, 1))
    _scored(second, 8, date(2026, 6, 1))
    _scored(third, 8)
    _genre("action", first, second, third, _game("Untested"))

    [card] = reviews_services.genre_cards()

    assert (card.game_count, card.reviewed_count) == (4, 3)
    # (7 + 8 + 8) / 3 = 7.67; with every review it would be 7.0.
    assert card.average_score == 7.7


@pytest.mark.django_db
def test_genre_cards_sorted_by_name_with_untested_genres() -> None:
    """Genres are sorted by name; a genre with only untested games has no average."""
    reviewed = _game("Reviewed")
    untested = _game("Untested")
    _scored(reviewed, 6)
    _genre("rpg", untested)
    _genre("action", reviewed, untested)

    cards = reviews_services.genre_cards()

    assert [(c.slug, c.game_count, c.reviewed_count, c.average_score) for c in cards] == [
        ("action", 2, 1, 6.0),
        ("rpg", 1, 0, None),
    ]


@pytest.mark.django_db
def test_genre_page_reviewed_best_first_then_untested_by_title() -> None:
    """Reviewed games rank by latest score then date; untested ones follow by title."""
    older = _game("Older")
    newer = _game("Newer")
    replayed = _game("Replayed")
    echo = _game("Echo")
    delta = _game("delta")
    _scored(older, 8, date(2026, 3, 1))
    _scored(newer, 8, date(2026, 6, 1))
    _scored(replayed, 10, date(2026, 1, 1))
    _scored(replayed, 3, date(2026, 6, 1))
    _scored(_game("Outside"), 10)
    _genre("action", older, newer, replayed, echo, delta)

    page = reviews_services.genre_page(slug="action")

    assert [(card.game_id, card.score) for card in page.reviewed] == [
        (newer, 8),
        (older, 8),
        (replayed, 3),
    ]
    assert [game.title for game in page.untested] == ["delta", "Echo"]


@pytest.mark.django_db
def test_genre_pages_404_and_escape(client: Client) -> None:
    """An unknown genre is a 404; a hostile tag name or game title is escaped."""
    tags_services.create_tag(name=XSS, slug="xss")
    tags_services.add_game_to_tag(slug="xss", game_id=_game(XSS))

    assert client.get("/genres/inconnu/").status_code == 404
    for path in ("/genres/", "/genres/xss/"):
        html = client.get(path).content.decode()
        assert XSS not in html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


@pytest.mark.parametrize(
    ("slug", "icon"),
    [
        ("shoot-em-up", "shooter"),
        ("course-automobile", "racing"),
        ("jeu-de-role-rpg", "rpg"),
        ("plateforme-shooter-scrolling", "shooter"),
        ("action-aventure", "adventure"),
        ("divers", "generic"),
        ("transport", "generic"),
        ("controle", "generic"),
    ],
)
def test_genre_icon_picks_by_slug_keyword(slug: str, icon: str) -> None:
    """The most specific keyword wins, and short words only match whole slug words."""
    assert genre_icon(slug) == icon
