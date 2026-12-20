import itertools
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.test import Client
from django.utils import translation
from pytest_django import DjangoAssertNumQueries, Settings

from modules.games import services as games_services
from modules.games.services import GameMetadata, MediaFile
from modules.reviews import services as reviews_services
from modules.tags import services as tags_services

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
CRITERIA_SLUGS = [
    "graphismes",
    "animation",
    "bande-son",
    "jouabilite",
    "duree-de-vie",
    "tenue-dans-le-temps",
]
_SCREENSCRAPER_IDS = itertools.count(7000)


@pytest.mark.django_db
def test_create_review() -> None:
    """A review is created for an existing game."""
    game = games_services.create_game(title="Neon Drift", platform="PC")

    review = reviews_services.create_review(
        game_id=game.pk,
        scores={"jouabilite": 8},
        published_on=date(2026, 12, 16),
    )

    assert review.pk is not None
    assert review.game_id == game.pk
    assert review.score == 8
    assert review.published_on == date(2026, 12, 16)
    assert reviews_services.count_reviews() == 1


@pytest.mark.django_db
def test_create_review_rejects_score_above_10() -> None:
    """A score above 10 is rejected and nothing is saved."""
    game = games_services.create_game(title="Neon Drift", platform="PC")

    with pytest.raises(ValidationError):
        reviews_services.create_review(game_id=game.pk, scores={"jouabilite": 11})

    assert reviews_services.count_reviews() == 0


@pytest.mark.django_db
def test_home_lists_latest_reviews(client: Client) -> None:
    """The home page shows the latest reviews."""
    game = games_services.create_game(title="Neon Drift", platform="PC")
    reviews_services.create_review(game_id=game.pk, scores={"jouabilite": 8})

    response = client.get("/")

    assert response.status_code == 200
    assert "Neon Drift" in response.content.decode()


def _review(title: str, score: int, published_on: date) -> None:
    """Create a game and one review for it."""
    game = games_services.create_game(title=title, platform="PC")
    reviews_services.create_review(
        game_id=game.pk, scores={"jouabilite": score}, published_on=published_on
    )


@pytest.mark.django_db
def test_home_reviews_features_the_latest_and_grids_the_rest() -> None:
    """The most recent review is featured; the grid holds the next ones, newest first."""
    _review("Premier", 5, date(2026, 3, 1))
    _review("Deuxieme", 7, date(2026, 6, 1))
    _review("Troisieme", 8, date(2026, 9, 1))

    reviews = reviews_services.home_reviews(grid_size=9)

    assert reviews.featured is not None
    assert reviews.featured.game_title == "Troisieme"
    assert reviews.featured.score == 8
    assert [card.game_title for card in reviews.grid] == ["Deuxieme", "Premier"]


@pytest.mark.django_db
def test_home_reviews_grid_respects_its_size() -> None:
    """The grid never holds more than `grid_size` cards, featured review excluded."""
    for month in range(1, 5):
        _review(f"Jeu {month}", 6, date(2026, month, 1))

    reviews = reviews_services.home_reviews(grid_size=2)

    assert reviews.featured is not None
    assert reviews.featured.game_title == "Jeu 4"
    assert [card.game_title for card in reviews.grid] == ["Jeu 3", "Jeu 2"]


@pytest.mark.django_db
def test_home_reviews_without_reviews() -> None:
    """With no review, nothing is featured and the grid is empty."""
    reviews = reviews_services.home_reviews(grid_size=9)

    assert reviews.featured is None
    assert reviews.grid == []


@pytest.mark.django_db
def test_home_shows_featured_review_once(client: Client) -> None:
    """The featured review sits in its section and is not repeated in the grid."""
    _review("Ancien Jeu", 6, date(2026, 1, 10))
    _review("Nouveau Jeu", 9, date(2026, 12, 1))

    html = client.get("/").content.decode()

    featured, _, rest = html.partition('id="deja-testes"')
    assert 'id="banc-essai"' in featured
    assert "Nouveau Jeu" in featured
    assert "Nouveau Jeu" not in rest
    assert "Ancien Jeu" in rest


@pytest.mark.django_db
def test_home_with_a_single_review_has_no_latest_section(client: Client) -> None:
    """With one review, only the featured section is shown."""
    _review("Seul Jeu", 7, date(2026, 5, 5))

    html = client.get("/").content.decode()

    assert 'id="banc-essai"' in html
    assert 'id="deja-testes"' not in html


@pytest.mark.django_db
def test_home_without_reviews_shows_scene_and_empty_state(client: Client) -> None:
    """With no review, the chip scene and the invitation to write one are shown."""
    response = client.get("/")
    html = response.content.decode()

    assert response.status_code == 200
    assert 'class="chip"' in html
    assert "Undervolt Review" in html
    # The breathing halo copies the title through data-text (.chip-title::after)
    assert 'data-text="Undervolt Review"' in html
    assert 'class="header-pulse"' in html
    assert "img/logo.png" in html
    assert 'class="chip-logo"' in html
    assert "UVR-10" in html
    # The stats load inside the chip, as silkscreen marks, before the empty state
    chip_at = html.index('class="chip"')
    assert chip_at < html.index('hx-get="/stats/resume/"') < html.index("Aucun jeu sur le banc")
    assert "Mise sous tension…" in html
    assert "img/favicon.ico" in html
    assert "Aucun jeu sur le banc pour l'instant." in html
    assert 'id="banc-essai"' not in html


# Helpers for the stats and genre services


def _game(title: str = "Neon Drift", platform: str = "PC") -> int:
    """Create a game and return its id."""
    return games_services.create_game(title=title, platform=platform).pk


def _scored(game_id: int, score: int, published_on: date = date(2026, 12, 1)) -> int:
    """Review a game with a single Jouabilité score (the review score); return the review id."""
    review = reviews_services.create_review(
        game_id=game_id, scores={"jouabilite": score}, published_on=published_on
    )
    return review.pk


@pytest.fixture
def media_dir(settings: Settings, tmp_path: Path) -> Path:
    """Point MEDIA_ROOT at a temporary directory; return the directory of the source files."""
    settings.MEDIA_ROOT = tmp_path / "media"
    source = tmp_path / "source"
    source.mkdir()
    return source


def _imaged_game(source: Path, title: str, kinds: tuple[str, ...]) -> int:
    """Create a game with one PNG per media kind (box_2d is the cover); return its id."""
    media = []
    for kind in kinds:
        path = source / f"{uuid4().hex}.src"
        path.write_bytes(PNG)
        media.append(MediaFile(kind=kind, path=path, extension="png"))
    saved = games_services.save_game_metadata(
        metadata=GameMetadata(
            screenscraper_id=next(_SCREENSCRAPER_IDS),
            screenscraper_system_id=None,
            title=title,
            platform="PC",
            release_date=None,
            publisher="",
            developer="",
            players="",
            synopsis="",
            community_rating=None,
        ),
        media=media,
    )
    return saved.game_id


def _tag(slug: str, *game_ids: int) -> None:
    """Create a genre named after its slug, holding the given games."""
    tags_services.create_tag(name=slug.capitalize(), slug=slug)
    for game_id in game_ids:
        tags_services.add_game_to_tag(slug=slug, game_id=game_id)


# services: one_decimal


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (7.25, 7.3),
        (7.35, 7.4),
        (Decimal("7.35"), 7.4),
        (Decimal("7.25"), 7.3),
        (7.24, 7.2),
        (20 / 3, 6.7),
        (Decimal(22) / Decimal(3), 7.3),
        (0, 0.0),
        (10, 10.0),
    ],
)
def test_one_decimal_rounds_half_up(value: float | Decimal, expected: float) -> None:
    """Averages are rounded to one decimal half up, like review scores, and come out as floats."""
    result = reviews_services.one_decimal(value=value)

    assert result == expected
    assert type(result) is float


# services: criterion_averages


@pytest.mark.django_db
def test_criterion_averages_round_half_up() -> None:
    """Scores 7, 7, 7 and 8 average 7.25, shown as 7.3 (half up), not 7.2 (half even)."""
    game = _game()
    for score in (7, 7, 7, 8):
        reviews_services.create_review(game_id=game, scores={"graphismes": score})

    by_slug = {a.slug: a for a in reviews_services.criterion_averages()}

    assert by_slug["graphismes"].average == 7.3
    assert by_slug["graphismes"].scored_count == 4


@pytest.mark.django_db
def test_criterion_averages_lists_every_criterion_in_order() -> None:
    """Without reviews, every criterion is listed in order with its weight and no average."""
    averages = reviews_services.criterion_averages()

    assert [a.slug for a in averages] == CRITERIA_SLUGS
    assert [a.name for a in averages] == [
        "Graphismes",
        "Animation",
        "Bande-son",
        "Jouabilité",
        "Durée de vie",
        "Tenue dans le temps",
    ]
    assert [a.weight for a in averages] == [1, 1, 1, 3, 1, 2]
    assert [(a.average, a.scored_count) for a in averages] == [(None, 0)] * 6


@pytest.mark.django_db
def test_criterion_averages_skip_not_applicable_scores() -> None:
    """The average covers scored values only, rounded to one decimal, with their count."""
    game = _game()
    for scores in (
        {"graphismes": 7, "duree-de-vie": None},
        {"graphismes": 8, "duree-de-vie": 6},
        {"graphismes": 8, "duree-de-vie": None},
    ):
        reviews_services.create_review(game_id=game, scores=scores)

    by_slug = {a.slug: a for a in reviews_services.criterion_averages()}

    assert (by_slug["graphismes"].average, by_slug["graphismes"].scored_count) == (7.7, 3)
    assert (by_slug["duree-de-vie"].average, by_slug["duree-de-vie"].scored_count) == (6.0, 1)
    assert (by_slug["animation"].average, by_slug["animation"].scored_count) == (None, 0)


@pytest.mark.django_db
def test_criterion_averages_boundaries_0_and_10() -> None:
    """Scores of 0 and 10 average 5.0, and a criterion only scored 0 averages 0.0, not None."""
    game = _game()
    reviews_services.create_review(game_id=game, scores={"graphismes": 0, "animation": 0})
    reviews_services.create_review(game_id=game, scores={"graphismes": 10})

    by_slug = {a.slug: a for a in reviews_services.criterion_averages()}

    assert by_slug["graphismes"].average == 5.0
    assert by_slug["animation"].average == 0.0
    assert by_slug["animation"].scored_count == 1


@pytest.mark.django_db
def test_criterion_averages_names_follow_the_language() -> None:
    """Under English, criterion names are the English ones."""
    with translation.override("en"):
        names = [a.name for a in reviews_services.criterion_averages()]

    assert names == [
        "Graphics",
        "Animation",
        "Soundtrack",
        "Playability",
        "Longevity",
        "Timelessness",
    ]


# services: score_distribution


@pytest.mark.django_db
def test_score_distribution_without_reviews() -> None:
    """Without reviews, there are 11 empty buckets, from 0 to 10."""
    buckets = reviews_services.score_distribution()

    assert buckets == [reviews_services.ScoreBucket(score=p, count=0) for p in range(11)]


@pytest.mark.django_db
def test_score_distribution_counts_each_review_in_its_whole_point() -> None:
    """A 7.3 and a 7.8 count in 7, a 9.5 in 9, a 10.0 in 10 and a 0 in 0."""
    game = _game()
    # 22 / 3 = 7.33 -> 7.3; (8 * 3 + 7) / 4 = 7.75 -> 7.8; (10 * 3 + 8) / 4 = 9.5.
    seven_three = reviews_services.create_review(
        game_id=game, scores={"graphismes": 9, "animation": 7, "bande-son": 6}
    )
    seven_eight = reviews_services.create_review(
        game_id=game, scores={"jouabilite": 8, "graphismes": 7}
    )
    nine_five = reviews_services.create_review(
        game_id=game, scores={"jouabilite": 10, "graphismes": 8}
    )
    assert (seven_three.score, seven_eight.score, nine_five.score) == (
        Decimal("7.3"),
        Decimal("7.8"),
        Decimal("9.5"),
    )
    _scored(game, 10)
    _scored(game, 0)

    counts = [(b.score, b.count) for b in reviews_services.score_distribution()]

    assert counts == [
        (0, 1),
        (1, 0),
        (2, 0),
        (3, 0),
        (4, 0),
        (5, 0),
        (6, 0),
        (7, 2),
        (8, 0),
        (9, 1),
        (10, 1),
    ]


# services: score_extremes


@pytest.mark.django_db
def test_score_extremes_without_reviews() -> None:
    """Without reviews, there is neither a best nor a worst review."""
    assert reviews_services.score_extremes() == reviews_services.ScoreExtremes(
        best=None, worst=None
    )


@pytest.mark.django_db
def test_score_extremes_single_review_has_no_worst() -> None:
    """With a single review, it is the best one and there is no worst."""
    game = _game()
    _scored(game, 6)

    extremes = reviews_services.score_extremes()

    assert extremes.best is not None
    assert (extremes.best.game_id, extremes.best.score) == (game, 6)
    assert extremes.worst is None


@pytest.mark.django_db
def test_score_extremes_best_and_worst_cards() -> None:
    """The best and the worst reviews come out as cards with their game and score."""
    best = _game("Best", "PS5")
    worst = _game("Worst", "Switch")
    _scored(_game("Middle"), 5)
    _scored(best, 9)
    _scored(worst, 2)

    extremes = reviews_services.score_extremes()

    assert extremes.best is not None and extremes.worst is not None
    assert (extremes.best.game_id, extremes.best.game_title) == (best, "Best")
    assert (extremes.best.platform, extremes.best.score) == ("PS5", Decimal(9))
    assert (extremes.worst.game_id, extremes.worst.game_title) == (worst, "Worst")
    assert extremes.worst.score == Decimal(2)


@pytest.mark.django_db
def test_score_extremes_ties_go_to_the_most_recent_review() -> None:
    """Between equal scores, the most recent review wins, then the last created."""
    old_best = _game("Old best")
    new_best = _game("New best")
    old_worst = _game("Old worst")
    new_worst = _game("New worst")
    _scored(old_best, 9, date(2026, 1, 1))
    _scored(new_best, 9, date(2026, 6, 1))
    _scored(new_worst, 2, date(2026, 6, 1))
    _scored(old_worst, 2, date(2026, 1, 1))

    extremes = reviews_services.score_extremes()

    assert extremes.best is not None and extremes.worst is not None
    assert extremes.best.game_id == new_best
    assert extremes.worst.game_id == new_worst


@pytest.mark.django_db
def test_score_extremes_same_day_ties_go_to_the_last_created() -> None:
    """Equal scores on the same day: the review created last wins."""
    first = _game("First")
    second = _game("Second")
    low = _game("Low")
    _scored(first, 8)
    _scored(second, 8)
    _scored(low, 1)

    extremes = reviews_services.score_extremes()

    assert extremes.best is not None
    assert extremes.best.game_id == second


@pytest.mark.django_db
def test_score_extremes_all_tied_has_no_worst() -> None:
    """Two reviews tied at 8: the more recent one is the best, and there is no worst."""
    older = _game("Older")
    newer = _game("Newer")
    _scored(older, 8, date(2026, 1, 1))
    _scored(newer, 8, date(2026, 6, 1))

    extremes = reviews_services.score_extremes()

    assert extremes.best is not None
    assert (extremes.best.game_id, extremes.best.score) == (newer, 8)
    assert extremes.worst is None


@pytest.mark.django_db
def test_score_extremes_tied_best_with_a_lower_review() -> None:
    """Reviews 8, 8 and 5: the more recent 8 is the best and the 5 is the worst."""
    older = _game("Older")
    newer = _game("Newer")
    low = _game("Low")
    _scored(older, 8, date(2026, 1, 1))
    _scored(newer, 8, date(2026, 6, 1))
    _scored(low, 5, date(2026, 3, 1))

    extremes = reviews_services.score_extremes()

    assert extremes.best is not None and extremes.worst is not None
    assert (extremes.best.game_id, extremes.best.score) == (newer, 8)
    assert (extremes.worst.game_id, extremes.worst.score) == (low, 5)



@pytest.mark.django_db
def test_score_extremes_ignore_an_older_review_of_a_reviewed_again_game() -> None:
    """A game reviewed again counts by its latest review: its old 9 and old 2 are ignored."""
    again = _game("Again")
    steady = _game("Steady")
    other = _game("Other")
    _scored(again, 9, date(2026, 1, 1))
    _scored(again, 2, date(2026, 2, 1))
    _scored(again, 6, date(2026, 6, 1))
    _scored(steady, 8, date(2026, 3, 1))
    _scored(other, 4, date(2026, 4, 1))

    extremes = reviews_services.score_extremes()

    assert extremes.best is not None and extremes.worst is not None
    assert (extremes.best.game_id, extremes.best.score) == (steady, 8)
    assert (extremes.worst.game_id, extremes.worst.score) == (other, 4)


# services: _latest_review_by_game


@pytest.mark.django_db
def test_latest_review_by_game_keeps_the_most_recent_per_game() -> None:
    """Each game maps to its most recent review; same-day reviews go to the last created."""
    dated = _game("Dated")
    same_day = _game("Same day")
    other = _game("Other")
    unreviewed = _game("Unreviewed")
    _scored(dated, 9, date(2026, 6, 1))
    recent = _scored(dated, 3, date(2026, 9, 1))
    _scored(dated, 5, date(2026, 1, 1))
    _scored(same_day, 4, date(2026, 5, 5))
    last_created = _scored(same_day, 6, date(2026, 5, 5))
    _scored(other, 7)

    latest = reviews_services._latest_review_by_game(iter([dated, same_day, unreviewed]))

    assert set(latest) == {dated, same_day}
    assert latest[dated].pk == recent
    assert latest[same_day].pk == last_created


@pytest.mark.django_db
def test_latest_review_by_game_without_ids() -> None:
    """No game ids give an empty mapping."""
    _scored(_game(), 7)

    assert reviews_services._latest_review_by_game([]) == {}


# services: genre_cards


@pytest.mark.django_db
def test_genre_cards_without_genres() -> None:
    """Without any genre, there is no card."""
    assert reviews_services.genre_cards() == []


@pytest.mark.django_db
def test_genre_cards_genre_without_games() -> None:
    """A genre without games has no count, no average and no cover."""
    tags_services.create_tag(name="Course", slug="course")

    assert reviews_services.genre_cards() == [
        reviews_services.GenreCard(
            name="Course",
            slug="course",
            game_count=0,
            reviewed_count=0,
            average_score=None,
            covers=[],
        )
    ]


@pytest.mark.django_db
def test_genre_cards_average_the_latest_review_of_each_game() -> None:
    """The average uses each game's latest review only, rounded to one decimal."""
    first = _game("First")
    second = _game("Second")
    third = _game("Third")
    untested = _game("Untested")
    _scored(first, 2, date(2026, 1, 1))
    _scored(first, 7, date(2026, 6, 1))
    _scored(second, 10, date(2026, 1, 1))
    _scored(second, 8, date(2026, 6, 1))
    _scored(third, 8)
    _tag("action", first, second, third, untested)

    [card] = reviews_services.genre_cards()

    assert (card.name, card.slug) == ("Action", "action")
    assert card.game_count == 4
    # Reviewed games, not reviews: first and second count once despite two reviews each.
    assert card.reviewed_count == 3
    # (7 + 8 + 8) / 3 = 7.67; with every review it would be 7.0.
    assert card.average_score == 7.7


@pytest.mark.django_db
def test_genre_cards_average_rounds_half_up() -> None:
    """Latest reviews of 7.3 and 7.4 average 7.35, shown as 7.4 (half up)."""
    first = _game("First")
    second = _game("Second")
    # (9 + 7 + 6) / 3 = 7.33 -> 7.3; (8 * 3 + 7 + 6) / 5 = 7.4 (Jouabilité weighs 3).
    low = reviews_services.create_review(
        game_id=first, scores={"graphismes": 9, "animation": 7, "bande-son": 6}
    )
    high = reviews_services.create_review(
        game_id=second, scores={"jouabilite": 8, "graphismes": 7, "animation": 6}
    )
    assert (low.score, high.score) == (Decimal("7.3"), Decimal("7.4"))
    _tag("action", first, second)

    [card] = reviews_services.genre_cards()

    assert card.average_score == 7.4


@pytest.mark.django_db
def test_genre_cards_sorted_by_name_with_untested_genres() -> None:
    """Genres are sorted by name; a genre with only untested games has no average."""
    reviewed = _game("Reviewed")
    untested = _game("Untested")
    _scored(reviewed, 6)
    _tag("rpg", untested)
    _tag("action", reviewed, untested)

    cards = reviews_services.genre_cards()

    assert [(c.slug, c.game_count, c.reviewed_count, c.average_score) for c in cards] == [
        ("action", 2, 1, 6.0),
        ("rpg", 1, 0, None),
    ]
    assert cards[1].covers == []


@pytest.mark.django_db
def test_genre_cards_names_follow_the_language() -> None:
    """Under English, a genre card carries the English genre name."""
    game = _game()
    tags_services.set_game_genres(
        game_id=game, names=["Plateforme"], english_names={"Plateforme": "Platform"}
    )

    with translation.override("en"):
        english = [card.name for card in reviews_services.genre_cards()]
    french = [card.name for card in reviews_services.genre_cards()]

    assert english == ["Platform"]
    assert french == ["Plateforme"]


@pytest.mark.django_db
def test_genre_cards_covers_best_reviewed_first_then_untested_by_title(media_dir: Path) -> None:
    """Up to 4 covers: 3D box else cover, best reviewed first, then untested by title."""
    best = _imaged_game(media_dir, "Best", ("box_2d", "box_3d"))
    second = _imaged_game(media_dir, "Second", ("box_2d",))
    no_image = _imaged_game(media_dir, "No image", ())
    zulu = _imaged_game(media_dir, "Zulu", ("box_3d",))
    yankee = _imaged_game(media_dir, "Yankee", ("box_2d",))
    bravo = _imaged_game(media_dir, "bravo", ("box_2d", "box_3d"))
    _scored(second, 7)
    _scored(no_image, 8)
    _scored(best, 2, date(2026, 1, 1))
    _scored(best, 9, date(2026, 6, 1))
    _tag("action", zulu, yankee, bravo, no_image, second, best)
    games = games_services.get_game_summaries([best, second, bravo, yankee])

    [card] = reviews_services.genre_cards()

    assert reviews_services.GENRE_COVERS == 4
    assert card.covers == [
        games[best].box_3d_url,
        games[second].image_url,
        games[bravo].box_3d_url,
        games[yankee].image_url,
    ]
    assert all(card.covers)


@pytest.mark.django_db
def test_genre_cards_query_count_stays_flat(
    django_assert_max_num_queries: DjangoAssertNumQueries,
) -> None:
    """Building every genre card costs a fixed number of queries, whatever the game count."""
    for index in range(12):
        game = _game(f"Game {index}")
        _scored(game, index % 11)
        tags_services.set_game_genres(game_id=game, names=["Action", f"Genre {index % 4}"])

    with django_assert_max_num_queries(6):
        cards = reviews_services.genre_cards()

    assert len(cards) == 5


# services: genre_page


@pytest.mark.django_db
def test_genre_page_unknown_slug_raises() -> None:
    """An unknown genre raises TagNotFoundError."""
    with pytest.raises(tags_services.TagNotFoundError):
        reviews_services.genre_page(slug="inconnu")


@pytest.mark.django_db
def test_genre_page_genre_without_games() -> None:
    """A genre without games has neither reviewed nor untested games."""
    tags_services.create_tag(name="Course", slug="course")

    assert reviews_services.genre_page(slug="course") == reviews_services.GenrePage(
        name="Course", slug="course", reviewed=[], untested=[]
    )


@pytest.mark.django_db
def test_genre_page_reviewed_best_first_then_untested_by_title() -> None:
    """Reviewed games are sorted by score then most recent; untested ones by title."""
    older = _game("Older")
    newer = _game("Newer")
    top = _game("Top")
    echo = _game("Echo")
    delta = _game("delta")
    outside = _game("Outside")
    _scored(older, 8, date(2026, 3, 1))
    _scored(newer, 8, date(2026, 6, 1))
    _scored(top, 9, date(2026, 1, 1))
    _scored(outside, 10)
    _tag("action", older, newer, top, echo, delta)

    page = reviews_services.genre_page(slug="action")

    assert (page.name, page.slug) == ("Action", "action")
    assert [card.game_id for card in page.reviewed] == [top, newer, older]
    assert [card.score for card in page.reviewed] == [9, 8, 8]
    assert [game.title for game in page.untested] == ["delta", "Echo"]


@pytest.mark.django_db
def test_genre_page_uses_the_latest_review_of_each_game() -> None:
    """A game reviewed twice appears once, with its latest score, ranked by it."""
    replayed = _game("Replayed")
    steady = _game("Steady")
    _scored(replayed, 10, date(2026, 1, 1))
    _scored(replayed, 3, date(2026, 6, 1))
    _scored(steady, 5)
    _tag("action", replayed, steady)

    page = reviews_services.genre_page(slug="action")

    assert [(card.game_id, card.score) for card in page.reviewed] == [(steady, 5), (replayed, 3)]
    assert page.reviewed[1].published_on == date(2026, 6, 1)
    assert page.untested == []


@pytest.mark.django_db
def test_genre_page_same_day_ties_go_to_the_last_created() -> None:
    """Equal scores on the same day: the review created last comes first."""
    first = _game("First")
    second = _game("Second")
    _scored(first, 7)
    _scored(second, 7)
    _tag("action", first, second)

    page = reviews_services.genre_page(slug="action")

    assert [card.game_id for card in page.reviewed] == [second, first]


@pytest.mark.django_db
def test_genre_page_name_follows_the_language() -> None:
    """Under English, the genre page carries the English genre name."""
    game = _game()
    tags_services.set_game_genres(
        game_id=game, names=["Plateforme"], english_names={"Plateforme": "Platform"}
    )

    with translation.override("en"):
        page = reviews_services.genre_page(slug="plateforme")

    assert page.name == "Platform"
    assert [g.id for g in page.untested] == [game]
