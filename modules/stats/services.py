"""Statistics computed through the reviews module."""

from dataclasses import dataclass

from modules.reviews import services as reviews_services
from modules.reviews.services import CriterionAverage, ReviewCard, ScoreBucket


@dataclass(frozen=True, slots=True)
class StatsSummary:
    """Review count and average score, for the home chip."""

    review_count: int
    average_score: float | None


def summary() -> StatsSummary:
    """Return the review count and average score."""
    return StatsSummary(
        review_count=reviews_services.count_reviews(),
        average_score=reviews_services.average_score(),
    )


@dataclass(frozen=True, slots=True)
class PlatformAverage:
    """Average score and review count for one platform, rounded for display."""

    platform: str
    average_score: float
    review_count: int


def platform_averages() -> list[PlatformAverage]:
    """Return the average score per platform, rounded to one decimal, best first."""
    averages = [
        PlatformAverage(
            platform=item.platform,
            average_score=reviews_services.one_decimal(value=item.average_score),
            review_count=item.review_count,
        )
        for item in reviews_services.platform_scores()
    ]
    return sorted(averages, key=lambda a: (-a.average_score, a.platform.casefold()))


@dataclass(frozen=True, slots=True)
class StatsOverview:
    """Everything the stats page shows."""

    summary: StatsSummary
    best: ReviewCard | None
    worst: ReviewCard | None
    criteria: list[CriterionAverage]
    distribution: list[ScoreBucket]
    distribution_peak: int
    platforms: list[PlatformAverage]


def overview() -> StatsOverview:
    """Return the stats page data: key figures, extremes, criteria, distribution, platforms."""
    extremes = reviews_services.score_extremes()
    distribution = reviews_services.score_distribution()
    return StatsOverview(
        summary=summary(),
        best=extremes.best,
        worst=extremes.worst,
        criteria=reviews_services.criterion_averages(),
        distribution=distribution,
        distribution_peak=max((bucket.count for bucket in distribution), default=0),
        platforms=platform_averages(),
    )
