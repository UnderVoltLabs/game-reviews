"""Stats: the overview key figures, the score distribution, the extremes and the home fragment."""

from datetime import date
from decimal import Decimal

import pytest
from django.test import Client

from modules.games import services as games_services
from modules.reviews import services as reviews_services
from modules.stats import services as stats_services


def _reviews(title: str, platform: str, scores: list[int], published_on: date | None = None) -> int:
    """Create a game and one Jouabilité-only review per score; return the game id."""
    game_id = games_services.create_game(title=title, platform=platform).pk
    for score in scores:
        reviews_services.create_review(
            game_id=game_id,
            scores={"jouabilite": score},
            published_on=published_on or date(2026, 12, 1),
        )
    return game_id


@pytest.mark.django_db
def test_overview_without_reviews_is_empty_but_complete() -> None:
    """With no review, the overview has 11 empty buckets, no extremes and no platform."""
    overview = stats_services.overview()

    assert overview.summary == stats_services.StatsSummary(review_count=0, average_score=None)
    assert overview.best is None
    assert overview.worst is None
    assert [(b.score, b.count) for b in overview.distribution] == [(p, 0) for p in range(11)]
    assert overview.platforms == []


@pytest.mark.django_db
def test_overview_key_figures() -> None:
    """Count, average, extremes, distribution peak and platform averages (half up, best first)."""
    best = _reviews("Best", "PS5", [9])
    worst = _reviews("Worst", "Switch", [4])
    _reviews("Middle", "PC", [7, 7, 7, 8])

    overview = stats_services.overview()

    assert overview.summary.review_count == 6
    assert overview.best is not None and overview.best.game_id == best
    assert overview.worst is not None and overview.worst.game_id == worst
    assert overview.distribution_peak == 3
    # The PC average 7.25 rounds half up to 7.3, not half even to 7.2.
    assert [(p.platform, p.average_score) for p in overview.platforms] == [
        ("PS5", 9.0),
        ("PC", 7.3),
        ("Switch", 4.0),
    ]


@pytest.mark.django_db
def test_score_distribution_counts_each_review_in_its_whole_point() -> None:
    """A 7.3 counts in 7, a 9.5 in 9, a 10 in 10 and a 0 in 0."""
    game_id = _reviews("A", "PC", [10, 0])
    # 22 / 3 = 7.33 -> 7.3; (10 * 3 + 8) / 4 = 9.5.
    seven = reviews_services.create_review(
        game_id=game_id, scores={"graphismes": 9, "animation": 7, "bande-son": 6}
    )
    nine = reviews_services.create_review(
        game_id=game_id, scores={"jouabilite": 10, "graphismes": 8}
    )
    assert (seven.score, nine.score) == (Decimal("7.3"), Decimal("9.5"))

    counts = {b.score: b.count for b in reviews_services.score_distribution()}

    assert counts == {**dict.fromkeys(range(11), 0), 0: 1, 7: 1, 9: 1, 10: 1}


@pytest.mark.django_db
def test_score_extremes_use_each_games_latest_review() -> None:
    """A game reviewed again counts by its latest review: its old 9 and old 2 are ignored."""
    again = _reviews("Again", "PC", [9], date(2026, 1, 1))
    reviews_services.create_review(
        game_id=again, scores={"jouabilite": 2}, published_on=date(2026, 2, 1)
    )
    reviews_services.create_review(
        game_id=again, scores={"jouabilite": 6}, published_on=date(2026, 6, 1)
    )
    steady = _reviews("Steady", "PC", [8])
    other = _reviews("Other", "PC", [4])

    extremes = reviews_services.score_extremes()

    assert extremes.best is not None and extremes.worst is not None
    assert (extremes.best.game_id, extremes.best.score) == (steady, 8)
    assert (extremes.worst.game_id, extremes.worst.score) == (other, 4)


@pytest.mark.django_db
def test_score_extremes_all_tied_has_no_worst() -> None:
    """Two reviews tied at 8: the more recent one is the best, and there is no worst."""
    _reviews("Older", "PC", [8], date(2026, 1, 1))
    newer = _reviews("Newer", "PC", [8], date(2026, 6, 1))

    extremes = reviews_services.score_extremes()

    assert extremes.best is not None and extremes.best.game_id == newer
    assert extremes.worst is None


@pytest.mark.django_db
def test_summary_fragment_for_htmx(client: Client) -> None:
    """The home chip fragment is bare markup with the count and the French-formatted average."""
    _reviews("Neon Drift", "PC", [7, 8])

    response = client.get("/stats/resume/", HTTP_HX_REQUEST="true")

    html = response.content.decode()
    assert [t.name for t in response.templates] == ["stats/_summary.html"]
    assert "<html" not in html
    assert "<span>2 reviews</span>" in html
    assert "<span>Note moyenne 7,5 sur 10</span>" in html
