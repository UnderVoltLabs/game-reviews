"""Criteria: database constraints, weights and their recomputation, and top_criteria."""

from decimal import Decimal

import pytest
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import Client

from modules.games import services as games_services
from modules.reviews import services as reviews_services
from modules.reviews.models import Criterion, CriterionScore, Review
from tests.admin_login import login_verified


def _game(title: str = "Neon Drift") -> int:
    """Create a bare game and return its id."""
    return games_services.create_game(title=title, platform="PC").pk


def _score(review_id: int) -> Decimal:
    """Return a review's stored score."""
    return Review.objects.get(pk=review_id).score


@pytest.mark.django_db
@pytest.mark.parametrize("case", ["review score", "criterion score", "criterion weight"])
def test_check_constraints_refuse_out_of_range_values(case: str) -> None:
    """Out-of-range values written past validation are refused by a database CheckConstraint."""
    review = reviews_services.create_review(game_id=_game(), scores={"graphismes": 6})

    with pytest.raises(IntegrityError), transaction.atomic():
        if case == "review score":
            Review.objects.filter(pk=review.pk).update(score=Decimal("10.5"))
        elif case == "criterion score":
            CriterionScore.objects.filter(review_id=review.pk).update(score=11)
        else:
            Criterion.objects.filter(slug="graphismes").update(weight=11)

    assert _score(review.pk) == Decimal("6.0")
    assert Criterion.objects.get(slug="graphismes").weight == 1


@pytest.mark.django_db
def test_a_scored_criterion_cannot_be_deleted() -> None:
    """A criterion used by a review is protected from deletion."""
    reviews_services.create_review(game_id=_game(), scores={"jouabilite": 6})

    with pytest.raises(ProtectedError):
        Criterion.objects.get(slug="jouabilite").delete()


@pytest.mark.django_db
def test_recompute_all_scores_after_a_weight_change() -> None:
    """recompute_all_scores updates every review to the new weights and returns their count."""
    first = reviews_services.create_review(
        game_id=_game("Un"), scores={"jouabilite": 4, "graphismes": 8}
    )
    untouched = reviews_services.create_review(
        game_id=_game("Deux"), scores={"graphismes": 3, "animation": 4}
    )
    assert first.score == Decimal("5.0")

    Criterion.objects.filter(slug="jouabilite").update(weight=1)

    assert reviews_services.recompute_all_scores() == 2
    assert _score(first.pk) == Decimal("6.0")
    assert _score(untouched.pk) == Decimal("3.5")


@pytest.mark.django_db
def test_admin_weight_change_recomputes_every_score(client: Client) -> None:
    """Changing a weight in the criterion change form recomputes every review's score."""
    review = reviews_services.create_review(
        game_id=_game(), scores={"jouabilite": 4, "graphismes": 8}
    )
    criterion = Criterion.objects.get(slug="jouabilite")
    login_verified(client, User.objects.create_superuser("admin", "admin@example.com", "pw"))

    response = client.post(
        f"/admin/reviews/criterion/{criterion.pk}/change/",
        {
            "name": criterion.name,
            "slug": criterion.slug,
            "position": str(criterion.position),
            "weight": "1",
            "_save": "Enregistrer",
        },
    )

    assert response.status_code == 302
    assert Criterion.objects.get(slug="jouabilite").weight == 1
    assert _score(review.pk) == Decimal("6.0")


@pytest.mark.django_db
def test_top_criteria_highest_first_ties_in_order_without_not_applicable() -> None:
    """The 3 best scored criteria come highest first, ties in criterion order, N/A skipped."""
    review = reviews_services.create_review(
        game_id=_game(),
        scores={
            "graphismes": 6,
            "animation": 9,
            "bande-son": 8,
            "jouabilite": 9,
            "duree-de-vie": None,
            "tenue-dans-le-temps": 4,
        },
    )

    top = reviews_services.top_criteria(review_id=review.pk)

    assert [(gauge.slug, gauge.score, gauge.weight) for gauge in top] == [
        ("animation", 9, 1),
        ("jouabilite", 9, 3),
        ("bande-son", 8, 1),
    ]
    short = reviews_services.create_review(
        game_id=_game("Court"), scores={"graphismes": 5, "animation": None}
    )
    assert [g.slug for g in reviews_services.top_criteria(review_id=short.pk)] == ["graphismes"]
