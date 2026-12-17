"""Statistiques calculées à partir du module reviews."""

from dataclasses import dataclass

from modules.reviews import services as reviews_services


@dataclass(frozen=True, slots=True)
class StatsSummary:
    review_count: int
    average_score: float | None


def summary() -> StatsSummary:
    return StatsSummary(
        review_count=reviews_services.count_reviews(),
        average_score=reviews_services.average_score(),
    )
