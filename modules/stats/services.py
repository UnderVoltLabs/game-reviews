"""Statistics computed through the reviews module."""

from dataclasses import dataclass

from modules.reviews import services as reviews_services


@dataclass(frozen=True, slots=True)
class StatsSummary:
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
    """Return the average score per platform, rounded to one decimal."""
    return [
        PlatformAverage(
            platform=item.platform,
            average_score=round(item.average_score, 1),
            review_count=item.review_count,
        )
        for item in reviews_services.platform_scores()
    ]
