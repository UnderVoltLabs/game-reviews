"""Public API of the reviews module. Other modules go through here, never through models.py."""

from dataclasses import dataclass
from datetime import date

from django.db.models import Avg, QuerySet
from django.utils.text import Truncator

from modules.games import services as games_services
from modules.reviews.models import Review


def create_review(
    *, game_id: int, score: int, body: str, published_on: date | None = None
) -> Review:
    """Validate and save a review; raise GameNotFoundError or ValidationError."""
    games_services.get_game(game_id)  # game existence checked through the games module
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
    """Data for one review card on the home page."""

    game_title: str
    platform: str
    image_url: str | None
    score: int
    excerpt: str
    published_on: date


def latest_reviews(*, limit: int = 10) -> QuerySet[Review]:
    """Return the most recent reviews."""
    return Review.objects.all()[:limit]


def latest_review_cards(*, limit: int = 10) -> list[ReviewCard]:
    """Return the most recent reviews as home page cards."""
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


@dataclass(frozen=True, slots=True)
class HomeReviews:
    """Reviews shown on the home page: the featured one, then the grid."""

    featured: ReviewCard | None
    grid: list[ReviewCard]


def home_reviews(*, grid_size: int) -> HomeReviews:
    """Return the most recent review as featured and the next `grid_size` ones as the grid."""
    cards = latest_review_cards(limit=grid_size + 1)
    return HomeReviews(featured=cards[0] if cards else None, grid=cards[1:])


def average_score() -> float | None:
    """Return the average score, or None when there are no reviews."""
    value = Review.objects.aggregate(avg=Avg("score"))["avg"]
    return float(value) if value is not None else None


def count_reviews() -> int:
    """Return the number of reviews."""
    return Review.objects.count()
