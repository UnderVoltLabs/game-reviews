"""Reviews: the computed score, create_review and the home page selection."""

from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from modules.games import services as games_services
from modules.reviews import services as reviews_services
from modules.reviews.models import CriterionScore

SEEDED_WEIGHTS = [1, 1, 1, 3, 1, 2]
AT_LEAST_ONE = "Au moins un critère doit être noté."


def _game(title: str = "Neon Drift") -> int:
    """Create a bare game and return its id."""
    return games_services.create_game(title=title, platform="PC").pk


def _counts() -> tuple[int, int]:
    """Return the number of reviews and of criterion scores."""
    return reviews_services.count_reviews(), CriterionScore.objects.count()


# compute_score


@pytest.mark.parametrize(
    ("values", "weights", "expected"),
    [
        ([7, 7, 7, 8], None, "7.3"),
        ([9, 9, 9, 4, 7, 5], SEEDED_WEIGHTS, "6.2"),
        ([4, None, 9], [3, 2, 1], "5.3"),
        ([0, 0], None, "0.0"),
        ([10, 10], [1, 10], "10.0"),
    ],
    ids=["half-up", "weighted", "n/a-drops-with-its-weight", "zero", "ten"],
)
def test_compute_score_weighted_mean_rounded_half_up(
    values: list[int | None], weights: list[int] | None, expected: str
) -> None:
    """The score is the weighted mean of the scored criteria, rounded half up to one decimal."""
    if weights is None:
        score = reviews_services.compute_score(values=values)
    else:
        score = reviews_services.compute_score(values=values, weights=weights)

    assert score == Decimal(expected)
    assert score.as_tuple().exponent == -1


@pytest.mark.parametrize("values", [[], [None, None]])
def test_compute_score_needs_one_scored_criterion(values: list[int | None]) -> None:
    """With nothing scored, compute_score raises the French ValidationError."""
    with pytest.raises(ValidationError) as error:
        reviews_services.compute_score(values=values)

    assert error.value.messages == [AT_LEAST_ONE]


# create_review


@pytest.mark.django_db
def test_create_review_stores_the_weighted_score_and_each_criterion() -> None:
    """The review gets the weighted mean, today's date and one row per given criterion."""
    review = reviews_services.create_review(
        game_id=_game(), scores={"jouabilite": 4, "graphismes": 8, "animation": None}
    )

    # (4 * 3 + 8) / 4 = 5.0: the not-applicable animation is left out.
    assert review.score == Decimal("5.0")
    assert review.published_on == date.today()
    rows = dict(
        CriterionScore.objects.filter(review_id=review.pk).values_list("criterion__slug", "score")
    )
    assert rows == {"jouabilite": 4, "graphismes": 8, "animation": None}


@pytest.mark.django_db
def test_create_review_accepts_criterion_bounds_0_and_10() -> None:
    """Criterion scores 0 and 10 are accepted (jouabilite 0 counts three times)."""
    review = reviews_services.create_review(
        game_id=_game(), scores={"jouabilite": 0, "bande-son": 10}
    )

    assert review.score == Decimal("2.5")


@pytest.mark.django_db
@pytest.mark.parametrize("bad", [11, -1])
def test_create_review_rejects_an_out_of_range_criterion_atomically(bad: int) -> None:
    """A criterion score outside 0-10 is rejected and the review is rolled back."""
    with pytest.raises(ValidationError):
        # The mean stays valid, so the review row is written before the bad criterion.
        reviews_services.create_review(
            game_id=_game(), scores={"jouabilite": 0 if bad > 10 else 10, "bande-son": bad}
        )

    assert _counts() == (0, 0)


@pytest.mark.django_db
@pytest.mark.parametrize("scores", [{"jouabilite": None}, {"jouabilite": 8, "inconnu": 5}])
def test_create_review_rejects_nothing_scored_or_an_unknown_criterion(
    scores: dict[str, int | None],
) -> None:
    """A review with no scored criterion or an unknown slug is rejected; nothing is saved."""
    with pytest.raises(ValidationError):
        reviews_services.create_review(game_id=_game(), scores=scores)

    assert _counts() == (0, 0)


@pytest.mark.django_db
def test_create_review_checks_the_game() -> None:
    """A review for a missing game raises GameNotFoundError and saves nothing."""
    with pytest.raises(games_services.GameNotFoundError):
        reviews_services.create_review(game_id=999999, scores={"jouabilite": 5})

    assert _counts() == (0, 0)


@pytest.mark.django_db
def test_recompute_score_drops_a_criterion_turned_not_applicable() -> None:
    """A criterion set to N/A is left out of the recomputed, stored score."""
    review = reviews_services.create_review(
        game_id=_game(), scores={"jouabilite": 2, "bande-son": 8, "graphismes": 9}
    )
    CriterionScore.objects.filter(review_id=review.pk, criterion__slug="jouabilite").update(
        score=None
    )

    assert reviews_services.recompute_score(review_id=review.pk) == Decimal("8.5")
    assert reviews_services.latest_review_cards()[0].score == Decimal("8.5")


# home page


@pytest.mark.django_db
def test_home_reviews_features_the_latest_and_grids_the_rest() -> None:
    """The most recent review is featured; the grid holds the next ones, newest first."""
    for title, month in (("Premier", 3), ("Deuxieme", 6), ("Troisieme", 9)):
        reviews_services.create_review(
            game_id=_game(title), scores={"jouabilite": 7}, published_on=date(2026, month, 1)
        )

    reviews = reviews_services.home_reviews(grid_size=1)

    assert reviews.featured is not None
    assert reviews.featured.game_title == "Troisieme"
    assert [card.game_title for card in reviews.grid] == ["Deuxieme"]
