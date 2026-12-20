"""Public API of the reviews module. Other modules go through here, never through models.py."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Avg, Count, QuerySet, Sum
from django.utils.functional import Promise
from django.utils.translation import gettext_lazy as _

from config.i18n import fallback_lang, localized
from modules.games import services as games_services
from modules.games.services import GameDetail, GameSummary
from modules.reviews.models import Criterion, CriterionScore, Review
from modules.tags import services as tags_services
from modules.tags.services import TagSummary

SCORE_STEP = Decimal("0.1")


def compute_score(*, values: Iterable[int | None], weights: Iterable[int] | None = None) -> Decimal:
    """Return the weighted mean of the scored criteria (weight 1 by default), rounded half up."""
    values = list(values)
    weights = [1] * len(values) if weights is None else list(weights)
    if any(weight < 1 for weight in weights):
        raise ValueError("criterion weights must be at least 1")
    pairs = zip(values, weights, strict=True)
    scored = [(value, weight) for value, weight in pairs if value is not None]
    if not scored:
        raise ValidationError("Au moins un critère doit être noté.")
    total = sum(Decimal(value * weight) for value, weight in scored)
    mean = total / Decimal(sum(weight for _, weight in scored))
    return mean.quantize(SCORE_STEP, rounding=ROUND_HALF_UP)


def create_review(
    *, game_id: int, scores: Mapping[str, int | None], published_on: date | None = None
) -> Review:
    """Validate and save a review from its criterion scores keyed by slug; None means N/A."""
    games_services.get_game(game_id)  # game existence checked through the games module
    criteria = {criterion.slug: criterion for criterion in Criterion.objects.all()}
    unknown = sorted(set(scores) - set(criteria))
    if unknown:
        raise ValidationError(f"Critères inconnus : {', '.join(unknown)}.")
    with transaction.atomic():
        review = Review(
            game_id=game_id,
            score=compute_score(
                values=scores.values(), weights=[criteria[slug].weight for slug in scores]
            ),
            published_on=published_on or date.today(),
        )
        review.full_clean()
        review.save()
        for slug, value in scores.items():
            criterion_score = CriterionScore(review=review, criterion=criteria[slug], score=value)
            criterion_score.full_clean()
            criterion_score.save()
    return review


def recompute_score(*, review_id: int) -> Decimal:
    """Recompute and save a review's score from its criterion scores; return it."""
    review = Review.objects.get(pk=review_id)
    rows = list(
        CriterionScore.objects.filter(review_id=review_id).values_list("score", "criterion__weight")
    )
    review.score = compute_score(
        values=[score for score, _ in rows], weights=[weight for _, weight in rows]
    )
    review.full_clean()
    review.save(update_fields=["score"])
    return review.score


def recompute_all_scores() -> int:
    """Recompute every review with a scored criterion, after a weight changed; return the count."""
    with transaction.atomic():
        # A review with nothing scored keeps its stored score, as in migration 0003.
        review_ids = list(
            Review.objects.filter(criterion_scores__score__isnull=False)
            .values_list("pk", flat=True)
            .distinct()
        )
        for review_id in review_ids:
            recompute_score(review_id=review_id)
    return len(review_ids)


@dataclass(frozen=True, slots=True)
class CriterionGauge:
    """One criterion of a review: its name, weight and score, None when not applicable."""

    name: str
    slug: str
    score: int | None
    weight: int = 1


def review_criteria(*, review_id: int) -> list[CriterionGauge]:
    """Return every criterion in order with the review's score on it (None when N/A)."""
    scores = dict(
        CriterionScore.objects.filter(review_id=review_id).values_list("criterion_id", "score")
    )
    return [
        CriterionGauge(
            name=localized(criterion.name, criterion.name_en),
            slug=criterion.slug,
            score=scores.get(criterion.pk),
            weight=criterion.weight,
        )
        for criterion in Criterion.objects.all()
    ]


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
    score: Decimal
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
        # A max of 7 keeps every 7.x score: the bound covers the whole unit.
        queryset = queryset.filter(score__lt=max_score + 1)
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
    totals: dict[str, Decimal] = defaultdict(Decimal)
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
            average_score=float(totals[platform] / counts[platform]),
            review_count=counts[platform],
        )
        for platform in sorted(counts)
    ]


def top_criteria(*, review_id: int, limit: int = 3) -> list[CriterionGauge]:
    """Return a review's best scored criteria, highest first, ties in criterion order."""
    rows = (
        CriterionScore.objects.filter(review_id=review_id, score__isnull=False)
        .select_related("criterion")
        .order_by("-score", "criterion__position", "criterion__pk")[:limit]
    )
    return [
        CriterionGauge(
            name=localized(row.criterion.name, row.criterion.name_en),
            slug=row.criterion.slug,
            score=row.score,
            weight=row.criterion.weight,
        )
        for row in rows
    ]


@dataclass(frozen=True, slots=True)
class HomeReviews:
    """Reviews shown on the home page: the featured one with its best criteria, then the grid."""

    featured: ReviewCard | None
    featured_criteria: list[CriterionGauge]
    grid: list[ReviewCard]


def home_reviews(*, grid_size: int) -> HomeReviews:
    """Return the most recent review as featured, with its 3 best criteria, then the grid."""
    reviews = list(latest_reviews(limit=grid_size + 1))
    cards = _build_cards(reviews)
    return HomeReviews(
        featured=cards[0] if cards else None,
        featured_criteria=top_criteria(review_id=reviews[0].pk) if reviews else [],
        grid=cards[1:],
    )


def one_decimal(*, value: float | Decimal) -> float:
    """Round an average to one decimal, half up like the review scores (7.25 gives 7.3)."""
    return float(Decimal(str(value)).quantize(SCORE_STEP, rounding=ROUND_HALF_UP))


@dataclass(frozen=True, slots=True)
class CriterionAverage:
    """Average score given on one criterion across the reviews that score it."""

    name: str
    slug: str
    weight: int
    average: float | None
    scored_count: int


def criterion_averages() -> list[CriterionAverage]:
    """Return every criterion in order with its average score (None when never scored)."""
    stats = {
        row["criterion_id"]: row
        for row in CriterionScore.objects.filter(score__isnull=False)
        .values("criterion_id")
        .annotate(avg=Avg("score"), count=Count("id"))
    }
    return [
        CriterionAverage(
            name=localized(criterion.name, criterion.name_en),
            slug=criterion.slug,
            weight=criterion.weight,
            average=one_decimal(value=row["avg"]) if row else None,
            scored_count=row["count"] if row else 0,
        )
        for criterion in Criterion.objects.all()
        for row in [stats.get(criterion.pk)]
    ]


@dataclass(frozen=True, slots=True)
class ScoreBucket:
    """How many reviews scored within one whole point (7 holds 7.0 to 7.9)."""

    score: int
    count: int


def score_distribution() -> list[ScoreBucket]:
    """Return the review count for each whole point from 0 to 10."""
    counts = [0] * 11
    for score in Review.objects.values_list("score", flat=True):
        counts[min(int(score), 10)] += 1
    return [ScoreBucket(score=point, count=count) for point, count in enumerate(counts)]


@dataclass(frozen=True, slots=True)
class ScoreExtremes:
    """The best and the worst review; worst is None when every review has the same score."""

    best: ReviewCard | None
    worst: ReviewCard | None


def score_extremes() -> ScoreExtremes:
    """Return the best and the worst game by its latest review, as cards (ties: most recent)."""
    # Latest review per game only: the card links to the game page, which shows that review.
    latest = Review.objects.order_by("game_id", "-published_on", "-id").distinct("game_id")
    candidates = Review.objects.filter(pk__in=latest.values("pk"))
    best = candidates.order_by("-score", "-published_on", "-id").first()
    worst = candidates.order_by("score", "-published_on", "-id").first()
    if best is None or worst is None:
        return ScoreExtremes(best=None, worst=None)
    if worst.score == best.score:
        return ScoreExtremes(best=_build_cards([best])[0], worst=None)
    best_card, worst_card = _build_cards([best, worst])
    return ScoreExtremes(best=best_card, worst=worst_card)


def _latest_review_by_game(game_ids: Iterable[int]) -> dict[int, Review]:
    """Return each given game's most recent review, keyed by game id."""
    latest: dict[int, Review] = {}
    reviews = Review.objects.filter(game_id__in=set(game_ids)).order_by("-published_on", "-id")
    for review in reviews:
        latest.setdefault(review.game_id, review)
    return latest


# Covers shown on a genre card.
GENRE_COVERS = 4


@dataclass(frozen=True, slots=True)
class GenreCard:
    """One genre on the genres page: its games, the average of their reviews, a few covers."""

    name: str
    slug: str
    game_count: int
    reviewed_count: int
    average_score: float | None
    covers: list[str]


def genre_cards() -> list[GenreCard]:
    """Return every genre with the average of its games' latest reviews and up to 4 covers."""
    tags = tags_services.list_tags()
    ids_by_tag = tags_services.game_ids_by_tag()
    all_ids = {game_id for ids in ids_by_tag.values() for game_id in ids}
    games = games_services.get_game_summaries(all_ids)
    latest = _latest_review_by_game(all_ids)
    cards = []
    for tag in tags:
        ids = [game_id for game_id in ids_by_tag.get(tag.slug, []) if game_id in games]
        scores = [latest[game_id].score for game_id in ids if game_id in latest]
        # Best reviewed games first, then the untested ones by title.
        ordered = sorted(
            ids,
            key=lambda game_id: (
                game_id not in latest,
                -latest[game_id].score if game_id in latest else Decimal(0),
                games[game_id].title.casefold(),
            ),
        )
        covers = [
            url
            for game_id in ordered
            for url in [games[game_id].box_3d_url or games[game_id].image_url]
            if url
        ]
        cards.append(
            GenreCard(
                name=tag.name,
                slug=tag.slug,
                game_count=tag.game_count,
                reviewed_count=len(scores),
                average_score=one_decimal(value=sum(scores) / len(scores)) if scores else None,
                covers=covers[:GENRE_COVERS],
            )
        )
    return cards


@dataclass(frozen=True, slots=True)
class GenrePage:
    """One genre: its reviewed games as cards, best first, then the games not yet tested."""

    name: str
    slug: str
    reviewed: list[ReviewCard]
    untested: list[GameSummary]


def genre_page(*, slug: str) -> GenrePage:
    """Return a genre's page data; raise tags_services.TagNotFoundError for an unknown slug."""
    detail = tags_services.tag_detail(slug=slug)
    latest = _latest_review_by_game(game.id for game in detail.games)
    reviews = sorted(latest.values(), key=lambda r: (-r.score, -r.published_on.toordinal(), -r.pk))
    return GenrePage(
        name=detail.name,
        slug=detail.slug,
        reviewed=_build_cards(reviews),
        untested=[game for game in detail.games if game.id not in latest],
    )


def average_score() -> float | None:
    """Return the average score, or None when there are no reviews."""
    value = Review.objects.aggregate(avg=Avg("score"))["avg"]
    return float(value) if value is not None else None


def count_reviews() -> int:
    """Return the number of reviews."""
    return Review.objects.count()


@dataclass(frozen=True, slots=True)
class GalleryImage:
    """One still of a game (screenshot, title screen, support) with its alt text."""

    url: str
    alt: str


@dataclass(frozen=True, slots=True)
class ReviewRow:
    """One criterion of the review, with the still shown beside it, if any."""

    criterion: CriterionGauge
    image: GalleryImage | None


@dataclass(frozen=True, slots=True)
class GamePage:
    """Everything the game page shows: metadata, genres, the latest review and its criteria."""

    detail: GameDetail
    genres: list[TagSummary]
    review: ReviewCard | None
    criteria: list[CriterionGauge]
    cover_url: str | None = None
    rows: list[ReviewRow] = field(default_factory=list)
    extra_images: list[GalleryImage] = field(default_factory=list)
    synopsis: str = ""
    synopsis_lang: str = ""


# Stills woven into the review, in this order, with their alt text (translated at render).
GALLERY_KINDS: tuple[tuple[str, str | Promise], ...] = (
    ("screenshot", _("Capture d'écran de %(title)s")),
    ("title_screen", _("Écran titre de %(title)s")),
    ("support", _("Support de %(title)s")),
)


def _cover_url(detail: GameDetail) -> str | None:
    """Return the 3D box when stored, else the plain cover, else None."""
    boxes = detail.media.get("box_3d")
    return boxes[0] if boxes else detail.image_url


def _gallery(detail: GameDetail) -> list[GalleryImage]:
    """Return the game's stills in display order, each with its alt text."""
    return [
        GalleryImage(url=url, alt=str(alt) % {"title": detail.title})
        for kind, alt in GALLERY_KINDS
        for url in detail.media.get(kind, [])
    ]


def _weave(
    criteria: list[CriterionGauge], images: list[GalleryImage]
) -> tuple[list[ReviewRow], list[GalleryImage]]:
    """Pair stills with every other criterion (1st, 3rd...); return the rows and the leftovers."""
    remaining = list(images)
    rows = [
        ReviewRow(
            criterion=criterion, image=remaining.pop(0) if index % 2 == 0 and remaining else None
        )
        for index, criterion in enumerate(criteria)
    ]
    return rows, remaining


def game_page(*, game_id: int) -> GamePage:
    """Return the game page data; raise GameNotFoundError for an unknown game."""
    detail = games_services.get_game_detail(game_id)
    genres = tags_services.tags_for_games([game_id]).get(game_id, [])
    latest = Review.objects.filter(game_id=game_id).order_by("-published_on", "-id").first()
    review = _build_cards([latest])[0] if latest is not None else None
    criteria = review_criteria(review_id=latest.pk) if latest is not None else []
    rows, extra_images = _weave(criteria, _gallery(detail))
    return GamePage(
        detail=detail,
        genres=genres,
        review=review,
        criteria=criteria,
        cover_url=_cover_url(detail),
        rows=rows,
        extra_images=extra_images,
        synopsis=localized(detail.synopsis, detail.synopsis_en),
        synopsis_lang=fallback_lang(detail.synopsis, detail.synopsis_en),
    )
