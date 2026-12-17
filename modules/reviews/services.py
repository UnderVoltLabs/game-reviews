"""API publique du module reviews. Les autres modules passent par ici, jamais par models.py."""

from dataclasses import dataclass
from datetime import date

from django.db.models import Avg, QuerySet
from django.utils.text import Truncator

from modules.games import services as games_services
from modules.reviews.models import Review


def create_review(
    *, game_id: int, score: int, body: str, published_on: date | None = None
) -> Review:
    """Crée une review. Lève GameNotFoundError si le jeu n'existe pas, ValidationError si la
    note sort de 0-10."""
    games_services.get_game(game_id)  # existence du jeu vérifiée via le module games
    review = Review(
        game_id=game_id,
        score=score,
        body=body,
        published_on=published_on or date.today(),
    )
    review.full_clean()
    review.save()
    return review


@dataclass(frozen=True, slots=True)
class ReviewCard:
    """Données d'une fiche de review sur la page d'accueil."""

    game_title: str
    platform: str
    image_url: str | None
    score: int
    excerpt: str
    published_on: date


def latest_reviews(*, limit: int = 10) -> QuerySet[Review]:
    return Review.objects.all()[:limit]


def latest_review_cards(*, limit: int = 10) -> list[ReviewCard]:
    reviews = list(latest_reviews(limit=limit))
    games = games_services.get_game_summaries(review.game_id for review in reviews)
    return [
        ReviewCard(
            game_title=games[review.game_id].title,
            platform=games[review.game_id].platform,
            image_url=games[review.game_id].image_url,
            score=review.score,
            excerpt=Truncator(review.body).chars(280),
            published_on=review.published_on,
        )
        for review in reviews
    ]


def average_score() -> float | None:
    value = Review.objects.aggregate(avg=Avg("score"))["avg"]
    return float(value) if value is not None else None


def count_reviews() -> int:
    return Review.objects.count()
