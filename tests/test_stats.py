from datetime import date

import pytest
from django.test import Client

from modules.games import services as games_services
from modules.reviews import services as reviews_services


@pytest.mark.django_db
def test_stats_summary_sentence(client: Client) -> None:
    """The stats fragment is one sentence with the count and the French-formatted average."""
    game = games_services.create_game(title="Neon Drift", platform="PC")
    for score in (7, 8):
        reviews_services.create_review(
            game_id=game.pk, score=score, body="Bien.", published_on=date(2026, 12, 1)
        )

    html = client.get("/stats/").content.decode()

    assert "2 reviews au compteur, note moyenne 7,5 sur 10" in html


@pytest.mark.django_db
def test_stats_summary_without_reviews(client: Client) -> None:
    """With no review, the fragment is empty: the home page's empty state already says it."""
    response = client.get("/stats/")

    assert response.status_code == 200
    assert response.content.decode().strip() == ""
