from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.test import Client

from modules.games import services as games_services
from modules.reviews import services as reviews_services


@pytest.mark.django_db
def test_create_review() -> None:
    """A review is created for an existing game."""
    game = games_services.create_game(title="Neon Drift", platform="PC")

    review = reviews_services.create_review(
        game_id=game.pk,
        score=8,
        body="Une conduite nerveuse et des circuits superbes.",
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
        reviews_services.create_review(game_id=game.pk, score=11, body="Trop bien.")

    assert reviews_services.count_reviews() == 0


@pytest.mark.django_db
def test_home_lists_latest_reviews(client: Client) -> None:
    """The home page shows the latest reviews."""
    game = games_services.create_game(title="Neon Drift", platform="PC")
    reviews_services.create_review(game_id=game.pk, score=8, body="Superbe.")

    response = client.get("/")

    assert response.status_code == 200
    assert "Neon Drift" in response.content.decode()


def _review(title: str, score: int, published_on: date) -> None:
    """Create a game and one review for it."""
    game = games_services.create_game(title=title, platform="PC")
    reviews_services.create_review(
        game_id=game.pk, score=score, body=f"Review de {title}.", published_on=published_on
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
    assert chip_at < html.index('hx-get="/stats/"') < html.index("Aucun jeu sur le banc")
    assert "Mise sous tension…" in html
    assert "img/favicon.ico" in html
    assert "Aucun jeu sur le banc pour l'instant." in html
    assert 'id="banc-essai"' not in html
