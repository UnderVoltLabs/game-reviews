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
