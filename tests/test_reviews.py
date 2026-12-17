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
