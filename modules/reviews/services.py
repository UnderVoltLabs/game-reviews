"""Public API of the reviews module. Other modules go through here, never through models.py."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from django.db.models import Avg, Count, QuerySet, Sum
from django.utils.text import Truncator

from modules.games import services as games_services
from modules.games.services import GameDetail
from modules.reviews.models import Review
from modules.tags import services as tags_services
from modules.tags.services import TagSummary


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

    game_id: int
    game_title: str
    platform: str
    image_url: str | None
    release_year: int | None
    box_3d_url: str | None
    genres: list[TagSummary]
    score: int
    excerpt: str
    published_on: date


def latest_reviews(*, limit: int = 10) -> QuerySet[Review]:
    """Return the most recent reviews."""
    return Review.objects.all()[:limit]


def _build_cards(reviews: list[Review]) -> list[ReviewCard]:
    """Turn reviews into cards, fetching games and genres in one call each."""
    game_ids = [review.game_id for review in reviews]
    games = games_services.get_game_summaries(game_ids)
    genres = tags_services.tags_for_games(game_ids)
    return [
        ReviewCard(
            game_id=review.game_id,
            game_title=games[review.game_id].title,
            platform=games[review.game_id].platform,
            image_url=games[review.game_id].image_url,
            release_year=games[review.game_id].release_year,
            box_3d_url=games[review.game_id].box_3d_url,
            genres=genres.get(review.game_id, []),
            score=review.score,
            excerpt=Truncator(review.body).chars(280),
            published_on=review.published_on,
        )
        for review in reviews
    ]


def latest_review_cards(*, limit: int = 10) -> list[ReviewCard]:
    """Return the most recent reviews as home page cards."""
    return _build_cards(list(latest_reviews(limit=limit)))


SORT_ORDERINGS: dict[str, tuple[str, ...]] = {
    "recent": ("-published_on", "-id"),
    "score_desc": ("-score", "-published_on", "-id"),
    "score_asc": ("score", "-published_on", "-id"),
}
SORT_KEYS: tuple[str, ...] = tuple(SORT_ORDERINGS)


def filtered_review_cards(
    *,
    platform: str | None,
    min_score: int | None,
    max_score: int | None,
    sort: str,
    limit: int,
) -> list[ReviewCard]:
    """Return at most `limit` cards, filtered by platform and score, with a whitelisted sort."""
    ordering = SORT_ORDERINGS.get(sort, SORT_ORDERINGS["recent"])
    queryset = Review.objects.all()
    if platform:
        queryset = queryset.filter(
            game_id__in=games_services.game_ids_for_platform(platform=platform)
        )
    if min_score is not None:
        queryset = queryset.filter(score__gte=min_score)
    if max_score is not None:
        queryset = queryset.filter(score__lte=max_score)
    return _build_cards(list(queryset.order_by(*ordering)[:limit]))


@dataclass(frozen=True, slots=True)
class PlatformScore:
    """Review-weighted average score and review count for one platform."""

    platform: str
    average_score: float
    review_count: int


def platform_scores() -> list[PlatformScore]:
    """Return the review-weighted average score per platform, sorted by platform name."""
    rows = list(Review.objects.values("game_id").annotate(total=Sum("score"), count=Count("id")))
    games = games_services.get_game_summaries(row["game_id"] for row in rows)
    totals: dict[str, int] = defaultdict(int)
    counts: dict[str, int] = defaultdict(int)
    for row in rows:
        game = games.get(row["game_id"])
        if game is None:
            continue
        totals[game.platform] += row["total"]
        counts[game.platform] += row["count"]
    return [
        PlatformScore(
            platform=platform,
            average_score=totals[platform] / counts[platform],
            review_count=counts[platform],
        )
        for platform in sorted(counts)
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


@dataclass(frozen=True, slots=True)
class GamePage:
    """Everything the game page shows: local metadata, genres and the latest review."""

    detail: GameDetail
    genres: list[TagSummary]
    review: ReviewCard | None
    review_body: str = ""
    cover_url: str | None = None


def _cover_url(detail: GameDetail) -> str | None:
    """Return the 3D box when stored, else the plain cover, else None."""
    boxes = detail.media.get("box_3d")
    return boxes[0] if boxes else detail.image_url


def game_page(*, game_id: int) -> GamePage:
    """Return the game page data; raise GameNotFoundError for an unknown game."""
    detail = games_services.get_game_detail(game_id)
    genres = tags_services.tags_for_games([game_id]).get(game_id, [])
    latest = Review.objects.filter(game_id=game_id).order_by("-published_on", "-id").first()
    review = _build_cards([latest])[0] if latest is not None else None
    return GamePage(
        detail=detail,
        genres=genres,
        review=review,
        review_body=latest.body if latest is not None else "",
        cover_url=_cover_url(detail),
    )
