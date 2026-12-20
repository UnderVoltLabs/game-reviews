import importlib
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from django.apps import apps as django_apps
from django.contrib.auth.models import User
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import Client

from modules.filters import services as filters_services
from modules.games import services as games_services
from modules.reviews import services as reviews_services
from modules.reviews.models import Criterion, CriterionScore, Review
from tests.admin_login import login_verified

SLUGS = [
    "graphismes",
    "animation",
    "bande-son",
    "jouabilite",
    "duree-de-vie",
    "tenue-dans-le-temps",
]
NAMES = [
    "Graphismes",
    "Animation",
    "Bande-son",
    "Jouabilité",
    "Durée de vie",
    "Tenue dans le temps",
]
SEEDED_WEIGHTS = [1, 1, 1, 3, 1, 2]
XSS = "<script>alert(1)</script>"
ESCAPED_XSS = "&lt;script&gt;alert(1)&lt;/script&gt;"
ADD_URL = "/admin/reviews/review/add/"
PREFIX = "criterion_scores"
AT_LEAST_ONE = "Au moins un critère doit être noté."


def _game(title: str = "Neon Drift", platform: str = "PC") -> int:
    """Create a bare game and return its id."""
    return games_services.create_game(title=title, platform=platform).pk


def _counts() -> tuple[int, int]:
    """Return the number of reviews and of criterion scores."""
    return reviews_services.count_reviews(), CriterionScore.objects.count()


# compute_score


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ([8], Decimal("8.0")),
        ([7, 8], Decimal("7.5")),
        ([7, 8, 8], Decimal("7.7")),
        ([1, 1, 2], Decimal("1.3")),
        ([7, 7, 7, 8], Decimal("7.3")),
        ([0, 0, 0, 1], Decimal("0.3")),
        ([9, 9, 9, 10], Decimal("9.3")),
        ([0, 0], Decimal("0.0")),
        ([10, 10, 10], Decimal("10.0")),
    ],
)
def test_compute_score_mean_rounded_half_up(values: list[int], expected: Decimal) -> None:
    """The score is the mean of the criteria, rounded half up to one decimal."""
    score = reviews_services.compute_score(values=values)

    assert score == expected
    assert score.as_tuple().exponent == -1


def test_compute_score_excludes_not_applicable() -> None:
    """None values (not applicable) are left out of the mean."""
    assert reviews_services.compute_score(values=[None, 7, None, 8, None]) == Decimal("7.5")
    assert reviews_services.compute_score(values=[0, None]) == Decimal("0.0")


@pytest.mark.parametrize("values", [[], [None], [None, None, None]])
def test_compute_score_rejects_no_scored_criterion(values: list[int | None]) -> None:
    """With nothing scored, compute_score raises a French ValidationError."""
    with pytest.raises(ValidationError) as error:
        reviews_services.compute_score(values=values)

    assert error.value.messages == [AT_LEAST_ONE]


def test_compute_score_accepts_a_generator() -> None:
    """compute_score takes any iterable, a one-shot generator included."""
    assert reviews_services.compute_score(values=(value for value in (6, 7))) == Decimal("6.5")


# create_review


@pytest.mark.django_db
def test_create_review_with_several_criteria_has_a_decimal_score() -> None:
    """Several weight-1 criteria give the rounded mean, and one row per given criterion."""
    game_id = _game()

    review = reviews_services.create_review(
        game_id=game_id,
        scores={"duree-de-vie": 7, "bande-son": 8, "graphismes": 8, "animation": None},
    )

    assert review.score == Decimal("7.7")
    rows = dict(
        CriterionScore.objects.filter(review_id=review.pk).values_list("criterion__slug", "score")
    )
    assert rows == {"duree-de-vie": 7, "bande-son": 8, "graphismes": 8, "animation": None}
    assert reviews_services.latest_review_cards()[0].score == Decimal("7.7")


@pytest.mark.django_db
def test_create_review_defaults_published_on_to_today() -> None:
    """Without a date, the review is published today."""
    review = reviews_services.create_review(game_id=_game(), scores={"jouabilite": 5})

    assert review.published_on == date.today()


@pytest.mark.django_db
def test_create_review_accepts_criterion_bounds_0_and_10() -> None:
    """Criterion scores 0 and 10 are accepted (jouabilite 0 counts three times)."""
    review = reviews_services.create_review(
        game_id=_game(), scores={"jouabilite": 0, "bande-son": 10}
    )

    assert review.score == Decimal("2.5")
    assert _counts() == (1, 2)


@pytest.mark.django_db
def test_create_review_with_every_criterion() -> None:
    """All six criteria can be scored at once; the score is their weighted mean."""
    review = reviews_services.create_review(
        game_id=_game(), scores=dict(zip(SLUGS, range(1, 7), strict=True))
    )

    # (1 + 2 + 3 + 4 * 3 + 5 + 6 * 2) / 9 = 3.888...
    assert review.score == Decimal("3.9")
    assert _counts() == (1, 6)


@pytest.mark.django_db
def test_create_review_rejects_an_unknown_slug_and_saves_nothing() -> None:
    """An unknown criterion slug is rejected, in French, and nothing is saved."""
    game_id = _game()

    with pytest.raises(ValidationError) as error:
        reviews_services.create_review(game_id=game_id, scores={"jouabilite": 8, "inconnu": 5})

    assert error.value.messages == ["Critères inconnus : inconnu."]
    assert _counts() == (0, 0)


@pytest.mark.django_db
@pytest.mark.parametrize("bad", [11, -1])
def test_create_review_rejects_an_out_of_range_criterion_atomically(bad: int) -> None:
    """A criterion score outside 0-10 is rejected and the review is rolled back."""
    game_id = _game()

    with pytest.raises(ValidationError):
        # The mean (5.5 or 4.5) is valid, so the review row is written before the bad criterion.
        reviews_services.create_review(
            game_id=game_id, scores={"jouabilite": 0 if bad > 10 else 10, "bande-son": bad}
        )

    assert _counts() == (0, 0)


@pytest.mark.django_db
@pytest.mark.parametrize("scores", [{}, {"jouabilite": None}, {slug: None for slug in SLUGS}])
def test_create_review_rejects_all_not_applicable(scores: dict[str, int | None]) -> None:
    """A review with no scored criterion is rejected and nothing is saved."""
    game_id = _game()

    with pytest.raises(ValidationError):
        reviews_services.create_review(game_id=game_id, scores=scores)

    assert _counts() == (0, 0)


@pytest.mark.django_db
def test_create_review_unknown_game_saves_nothing() -> None:
    """A review for a missing game raises GameNotFoundError and saves nothing."""
    with pytest.raises(games_services.GameNotFoundError):
        reviews_services.create_review(game_id=999999, scores={"jouabilite": 5})

    assert _counts() == (0, 0)


# recompute_score


@pytest.mark.django_db
def test_recompute_score_after_a_criterion_changes() -> None:
    """Changing a criterion score then recomputing updates the stored review score."""
    review = reviews_services.create_review(
        game_id=_game(), scores={"jouabilite": 7, "bande-son": 8}
    )
    CriterionScore.objects.filter(review_id=review.pk, criterion__slug="bande-son").update(score=10)

    # (7 * 3 + 10) / 4 = 7.75, rounded half up.
    assert reviews_services.recompute_score(review_id=review.pk) == Decimal("7.8")
    assert reviews_services.latest_review_cards()[0].score == Decimal("7.8")


@pytest.mark.django_db
def test_recompute_score_ignores_a_criterion_turned_not_applicable() -> None:
    """A criterion set to N/A is left out of the recomputed score."""
    review = reviews_services.create_review(
        game_id=_game(), scores={"jouabilite": 2, "bande-son": 8, "graphismes": 9}
    )
    CriterionScore.objects.filter(review_id=review.pk, criterion__slug="jouabilite").update(
        score=None
    )

    assert reviews_services.recompute_score(review_id=review.pk) == Decimal("8.5")


@pytest.mark.django_db
def test_recompute_score_rejects_all_not_applicable_and_keeps_the_score() -> None:
    """When every row becomes N/A, recompute raises and the stored score is unchanged."""
    review = reviews_services.create_review(game_id=_game(), scores={"jouabilite": 6})
    CriterionScore.objects.filter(review_id=review.pk).update(score=None)

    with pytest.raises(ValidationError):
        reviews_services.recompute_score(review_id=review.pk)

    assert reviews_services.latest_review_cards()[0].score == Decimal("6.0")


@pytest.mark.django_db
def test_recompute_score_missing_review() -> None:
    """Recomputing an unknown review raises a does-not-exist error."""
    with pytest.raises(ObjectDoesNotExist):
        reviews_services.recompute_score(review_id=999999)


# review_criteria


@pytest.mark.django_db
def test_migration_seeded_the_six_criteria_in_order() -> None:
    """Migration 0002 seeds the six criteria with positions 1 to 6."""
    rows = list(Criterion.objects.values_list("name", "slug", "position"))

    assert rows == list(zip(NAMES, SLUGS, range(1, 7), strict=True))


@pytest.mark.django_db
def test_review_criteria_lists_every_criterion_in_order() -> None:
    """Every criterion is listed in position order, None for those without a row."""
    review = reviews_services.create_review(
        game_id=_game(), scores={"graphismes": 9, "jouabilite": 6, "animation": None}
    )

    gauges = reviews_services.review_criteria(review_id=review.pk)

    assert [gauge.slug for gauge in gauges] == SLUGS
    assert [gauge.name for gauge in gauges] == NAMES
    assert {gauge.slug: gauge.score for gauge in gauges} == {
        **dict.fromkeys(SLUGS),
        "jouabilite": 6,
        "graphismes": 9,
    }


@pytest.mark.django_db
def test_review_criteria_include_a_criterion_added_later() -> None:
    """A criterion created after the review is listed as N/A, at its position."""
    review = reviews_services.create_review(game_id=_game(), scores={"graphismes": 6})
    Criterion.objects.create(name="Multijoueur", slug="multijoueur", position=0)

    gauges = reviews_services.review_criteria(review_id=review.pk)

    assert len(gauges) == 7
    assert gauges[0] == reviews_services.CriterionGauge(
        name="Multijoueur", slug="multijoueur", score=None
    )
    assert gauges[1].slug == "graphismes"
    assert gauges[1].score == 6


@pytest.mark.django_db
def test_review_criteria_of_a_missing_review_is_all_not_applicable() -> None:
    """An unknown review id gives every criterion with no score."""
    gauges = reviews_services.review_criteria(review_id=999999)

    assert [gauge.slug for gauge in gauges] == SLUGS
    assert all(gauge.score is None for gauge in gauges)


@pytest.mark.django_db
def test_game_page_criteria_follow_the_latest_review() -> None:
    """GamePage.criteria come from the latest review, and are empty without a review."""
    game_id = _game()
    assert reviews_services.game_page(game_id=game_id).criteria == []

    reviews_services.create_review(
        game_id=game_id, scores={"jouabilite": 3}, published_on=date(2026, 1, 1)
    )
    reviews_services.create_review(
        game_id=game_id, scores={"bande-son": 9}, published_on=date(2026, 6, 1)
    )

    scored = {
        gauge.slug: gauge.score
        for gauge in reviews_services.game_page(game_id=game_id).criteria
        if gauge.score is not None
    }
    assert scored == {"bande-son": 9}


@pytest.mark.django_db
def test_a_scored_criterion_cannot_be_deleted() -> None:
    """A criterion used by a review is protected from deletion."""
    reviews_services.create_review(game_id=_game(), scores={"jouabilite": 6})

    with pytest.raises(ProtectedError):
        Criterion.objects.get(slug="jouabilite").delete()


# rendering


@pytest.mark.django_db
def test_home_featured_and_card_show_a_decimal_score(client: Client) -> None:
    """The featured review and a grid card show "7,5" to people and 7.5 to the CSS."""
    reviews_services.create_review(
        game_id=_game("Ancien"),
        scores={"graphismes": 7, "bande-son": 8},
        published_on=date(2026, 1, 1),
    )
    reviews_services.create_review(
        game_id=_game("Nouveau"),
        scores={"graphismes": 8, "bande-son": 7},
        published_on=date(2026, 6, 1),
    )

    html = client.get("/").content.decode()

    featured, _, grid = html.partition('id="deja-testes"')
    for part in (featured, grid):
        assert 'aria-label="Note : 7,5 sur 10"' in part
        assert 'style="--score: 7.5"' in part
        assert '<span class="score-ring"></span>7,5</div>' in part
    assert "--score: 7,5" not in html


@pytest.mark.django_db
def test_home_whole_score_drops_the_decimal(client: Client) -> None:
    """A whole score shows "9", not "9,0"."""
    reviews_services.create_review(game_id=_game(), scores={"jouabilite": 9, "bande-son": 9})

    html = client.get("/").content.decode()

    assert 'aria-label="Note : 9 sur 10"' in html
    assert "9,0" not in html


@pytest.mark.django_db
def test_game_page_shows_decimal_score_and_criteria(client: Client) -> None:
    """The game page shows the decimal score, each criterion's score and N/A for the rest."""
    game_id = _game()
    reviews_services.create_review(
        game_id=game_id, scores={"graphismes": 7, "bande-son": 8, "animation": None}
    )

    response = client.get(f"/jeux/{game_id}/")
    html = response.content.decode()

    assert response.status_code == 200
    assert 'aria-label="Note : 7,5 sur 10"' in html
    assert 'style="--score: 7.5"' in html
    assert html.count('<div class="criterion">') == 6
    assert '<dt class="label">Graphismes</dt>' in html
    assert '<dt class="label">Bande-son</dt>' in html
    assert '<span class="criterion-gauge" style="--score: 7" aria-hidden="true">' in html
    assert '<span class="criterion-score">8<span class="sr-only"> sur 10</span>' in html
    assert html.count('<dd class="criterion-value criterion-na">Non applicable</dd>') == 4
    # Weighted criteria carry a coefficient after their name, so match the opening only.
    names_at = [html.index(f'<dt class="label">{name}') for name in NAMES]
    assert names_at == sorted(names_at)


@pytest.mark.django_db
def test_game_page_shows_criterion_bounds(client: Client) -> None:
    """Criterion scores 0 and 10 are shown as gauges, not as N/A."""
    game_id = _game()
    reviews_services.create_review(game_id=game_id, scores={"jouabilite": 0, "bande-son": 10})

    html = client.get(f"/jeux/{game_id}/").content.decode()

    assert '<span class="criterion-gauge" style="--score: 0" aria-hidden="true">' in html
    assert '<span class="criterion-gauge" style="--score: 10" aria-hidden="true">' in html
    assert html.count("Non applicable") == 4


@pytest.mark.django_db
def test_game_page_without_review_has_no_criteria(client: Client) -> None:
    """A game without review shows no criteria list."""
    game_id = _game()

    html = client.get(f"/jeux/{game_id}/").content.decode()

    assert '<dl class="criteria">' not in html
    assert "Non applicable" not in html


@pytest.mark.django_db
def test_game_page_escapes_a_criterion_name(client: Client) -> None:
    """A criterion name containing a script tag is escaped."""
    Criterion.objects.create(name=XSS, slug="xss", position=9)
    game_id = _game()
    reviews_services.create_review(game_id=game_id, scores={"xss": 5})

    html = client.get(f"/jeux/{game_id}/").content.decode()

    assert XSS not in html
    assert f'<dt class="label">{ESCAPED_XSS}</dt>' in html


# filters


@pytest.mark.django_db
def test_filters_bounds_with_a_decimal_score() -> None:
    """A 7.5 review is kept by note_min=7 and note_max=7 (whole unit), dropped by 6 and 8."""
    reviews_services.create_review(game_id=_game("Demi"), scores={"graphismes": 7, "bande-son": 8})

    def titles(*, min_score: int | None = None, max_score: int | None = None) -> list[str]:
        """Return the titles of the cards filtered by the given bounds."""
        cards = reviews_services.filtered_review_cards(
            platform=None, sort="recent", limit=10, min_score=min_score, max_score=max_score
        )
        return [card.game_title for card in cards]

    assert titles(min_score=7) == ["Demi"]
    assert titles(max_score=8) == ["Demi"]
    assert titles(max_score=7) == ["Demi"]
    assert titles(min_score=7, max_score=7) == ["Demi"]
    assert titles(max_score=6) == []
    assert titles(min_score=8) == []


@pytest.mark.django_db
def test_filters_view_with_a_decimal_score(client: Client) -> None:
    """The filter page keeps a 7.5 review for note_min=7 and drops it for note_max=6."""
    reviews_services.create_review(game_id=_game("Demi"), scores={"graphismes": 7, "bande-son": 8})

    assert len(filters_services.search({"note_min": "7"}).cards) == 1
    assert len(filters_services.search({"note_max": "6"}).cards) == 0
    included = client.get("/filtres/", {"note_min": "7"}).content.decode()
    excluded = client.get("/filtres/", {"note_max": "6"}).content.decode()
    assert "Demi" in included
    assert 'aria-label="Note : 7,5 sur 10"' in included
    assert "Demi" not in excluded


@pytest.mark.django_db
def test_filters_sort_decimal_scores() -> None:
    """Sorting by score orders decimal scores correctly."""
    reviews_services.create_review(game_id=_game("Sept"), scores={"jouabilite": 7})
    reviews_services.create_review(
        game_id=_game("SeptDemi"), scores={"graphismes": 7, "bande-son": 8}
    )
    reviews_services.create_review(game_id=_game("Huit"), scores={"jouabilite": 8})

    cards = reviews_services.filtered_review_cards(
        platform=None, min_score=None, max_score=None, sort="score_desc", limit=10
    )

    assert [card.game_title for card in cards] == ["Huit", "SeptDemi", "Sept"]


# admin


def _superuser(client: Client) -> None:
    """Log a superuser in."""
    user = User.objects.create_superuser("admin", "admin@example.com", "pw")
    login_verified(client, user)


def _add_data(game_id: int, scores: list[str]) -> dict[str, Any]:
    """Build the POST data of the review add form, one score per criterion row in order."""
    data: dict[str, Any] = {
        "game": str(game_id),
        "published_on": "2026-12-18",
        f"{PREFIX}-TOTAL_FORMS": str(len(scores)),
        f"{PREFIX}-INITIAL_FORMS": "0",
        f"{PREFIX}-MIN_NUM_FORMS": "0",
        f"{PREFIX}-MAX_NUM_FORMS": str(len(SLUGS)),
        "_save": "Enregistrer",
    }
    for index, score in enumerate(scores):
        data[f"{PREFIX}-{index}-id"] = ""
        data[f"{PREFIX}-{index}-review"] = ""
        data[f"{PREFIX}-{index}-score"] = score
    return data


def _change_data(review_id: int, game_id: int, scores: dict[str, str]) -> dict[str, Any]:
    """Build the POST data of the review change form from the rows it shows."""
    existing = list(CriterionScore.objects.filter(review_id=review_id))
    missing = list(Criterion.objects.exclude(scores__review_id=review_id))
    data: dict[str, Any] = {
        "game": str(game_id),
        "published_on": "2026-12-18",
        f"{PREFIX}-TOTAL_FORMS": str(len(existing) + len(missing)),
        f"{PREFIX}-INITIAL_FORMS": str(len(existing)),
        f"{PREFIX}-MIN_NUM_FORMS": "0",
        f"{PREFIX}-MAX_NUM_FORMS": str(len(SLUGS)),
        "_save": "Enregistrer",
    }
    for index, row in enumerate(existing):
        data[f"{PREFIX}-{index}-id"] = str(row.pk)
        data[f"{PREFIX}-{index}-review"] = str(review_id)
        current = "" if row.score is None else str(row.score)
        data[f"{PREFIX}-{index}-score"] = scores.get(row.criterion.slug, current)
    for index, criterion in enumerate(missing, start=len(existing)):
        data[f"{PREFIX}-{index}-id"] = ""
        data[f"{PREFIX}-{index}-review"] = str(review_id)
        data[f"{PREFIX}-{index}-score"] = scores.get(criterion.slug, "")
    return data


@pytest.mark.django_db
def test_admin_add_form_shows_one_row_per_criterion(client: Client) -> None:
    """The add form has six criterion rows, prefilled in order, with a locked criterion."""
    _superuser(client)

    response = client.get(ADD_URL)
    html = response.content.decode()

    assert response.status_code == 200
    assert f'name="{PREFIX}-TOTAL_FORMS" value="6"' in html
    assert f'name="{PREFIX}-MAX_NUM_FORMS" value="6"' in html
    for index in range(6):
        assert f'name="{PREFIX}-{index}-score"' in html
    assert f'name="{PREFIX}-6-score"' not in html
    formset = response.context["inline_admin_formsets"][0].formset
    assert [form.initial["criterion"] for form in formset.forms] == list(
        Criterion.objects.values_list("pk", flat=True)
    )
    assert all(form.fields["criterion"].disabled for form in formset.forms)
    assert 'name="score"' not in html


@pytest.mark.django_db
def test_admin_add_creates_review_with_computed_score(client: Client) -> None:
    """Posting the add form with some scores creates the review with the weighted mean."""
    game_id = _game()
    _superuser(client)
    scores = ["7", "", "8", "8", "", ""]

    response = client.post(ADD_URL, _add_data(game_id, scores))

    assert response.status_code == 302
    card = reviews_services.latest_review_cards()[0]
    assert card.game_id == game_id
    # (7 + 8 + 8 * 3) / 5: jouabilite counts three times.
    assert card.score == Decimal("7.8")
    gauges = reviews_services.game_page(game_id=game_id).criteria
    assert {gauge.slug: gauge.score for gauge in gauges if gauge.score is not None} == {
        "graphismes": 7,
        "bande-son": 8,
        "jouabilite": 8,
    }


@pytest.mark.django_db
def test_admin_add_ignores_a_tampered_criterion(client: Client) -> None:
    """The locked criterion column keeps its prefilled value even if the POST changes it."""
    game_id = _game()
    _superuser(client)
    data = _add_data(game_id, ["6", "", "", "", "", ""])
    data[f"{PREFIX}-0-criterion"] = str(Criterion.objects.get(slug="animation").pk)

    assert client.post(ADD_URL, data).status_code == 302

    assert list(CriterionScore.objects.values_list("criterion__slug", "score")) == [
        ("graphismes", 6)
    ]


@pytest.mark.django_db
def test_admin_add_with_all_scores_blank_is_rejected(client: Client) -> None:
    """Posting the add form with every criterion blank shows a French error and saves nothing."""
    game_id = _game()
    _superuser(client)

    response = client.post(ADD_URL, _add_data(game_id, [""] * 6))

    assert response.status_code == 200
    assert AT_LEAST_ONE in response.content.decode()
    assert _counts() == (0, 0)


@pytest.mark.django_db
@pytest.mark.parametrize("bad", ["11", "-1"])
def test_admin_add_with_an_out_of_range_score_is_rejected(client: Client, bad: str) -> None:
    """A criterion score outside 0-10 is refused by the add form and nothing is saved."""
    game_id = _game()
    _superuser(client)

    response = client.post(ADD_URL, _add_data(game_id, ["7", bad, "", "", "", ""]))

    assert response.status_code == 200
    assert _counts() == (0, 0)


@pytest.mark.django_db
def test_admin_add_accepts_bounds_0_and_10(client: Client) -> None:
    """Criterion scores 0 and 10 are accepted by the add form."""
    game_id = _game()
    _superuser(client)

    response = client.post(ADD_URL, _add_data(game_id, ["0", "10", "", "", "", ""]))

    assert response.status_code == 302
    assert reviews_services.latest_review_cards()[0].score == Decimal("5.0")


@pytest.mark.django_db
def test_admin_change_form_shows_existing_and_missing_rows(client: Client) -> None:
    """The change form shows the scored rows, then one prefilled row per missing criterion."""
    review = reviews_services.create_review(
        game_id=_game(), scores={"jouabilite": 7, "bande-son": 8}
    )
    _superuser(client)

    response = client.get(f"/admin/reviews/review/{review.pk}/change/")
    html = response.content.decode()

    assert response.status_code == 200
    assert f'name="{PREFIX}-TOTAL_FORMS" value="6"' in html
    assert f'name="{PREFIX}-INITIAL_FORMS" value="2"' in html
    formset = response.context["inline_admin_formsets"][0].formset
    extra_initial = [form.initial["criterion"] for form in formset.extra_forms]
    assert extra_initial == list(
        Criterion.objects.exclude(slug__in=["jouabilite", "bande-son"]).values_list("pk", flat=True)
    )


@pytest.mark.django_db
def test_admin_change_recomputes_the_score(client: Client) -> None:
    """Editing a criterion score in the admin recomputes the review score."""
    game_id = _game()
    review = reviews_services.create_review(
        game_id=game_id, scores={"jouabilite": 7, "bande-son": 8}
    )
    _superuser(client)

    response = client.post(
        f"/admin/reviews/review/{review.pk}/change/",
        _change_data(review.pk, game_id, {"bande-son": "10", "graphismes": "4"}),
    )

    assert response.status_code == 302
    assert reviews_services.latest_review_cards()[0].score == Decimal("7.0")
    scored = {
        gauge.slug: gauge.score
        for gauge in reviews_services.review_criteria(review_id=review.pk)
        if gauge.score is not None
    }
    assert scored == {"jouabilite": 7, "bande-son": 10, "graphismes": 4}


@pytest.mark.django_db
def test_admin_change_to_not_applicable_recomputes_the_score(client: Client) -> None:
    """Blanking one scored criterion in the admin drops it from the mean."""
    game_id = _game()
    review = reviews_services.create_review(
        game_id=game_id, scores={"jouabilite": 2, "bande-son": 8}
    )
    _superuser(client)

    response = client.post(
        f"/admin/reviews/review/{review.pk}/change/",
        _change_data(review.pk, game_id, {"jouabilite": ""}),
    )

    assert response.status_code == 302
    assert reviews_services.latest_review_cards()[0].score == Decimal("8.0")


@pytest.mark.django_db
def test_admin_change_blanking_every_criterion_is_rejected(client: Client) -> None:
    """Blanking every criterion of an existing review is refused and the score is kept."""
    game_id = _game()
    review = reviews_services.create_review(game_id=game_id, scores={"jouabilite": 6})
    _superuser(client)

    response = client.post(
        f"/admin/reviews/review/{review.pk}/change/",
        _change_data(review.pk, game_id, {"jouabilite": ""}),
    )

    assert response.status_code == 200
    assert AT_LEAST_ONE in response.content.decode()
    assert reviews_services.latest_review_cards()[0].score == Decimal("6.0")


@pytest.mark.django_db
def test_admin_criterion_changelist_lists_the_criteria(client: Client) -> None:
    """The criterion changelist shows the six seeded criteria."""
    _superuser(client)

    response = client.get("/admin/reviews/criterion/")
    html = response.content.decode()

    assert response.status_code == 200
    for name in NAMES:
        assert name in html


@pytest.mark.django_db
def test_admin_criteria_pages_need_a_login(client: Client) -> None:
    """The criterion admin redirects anonymous visitors to the login page."""
    for path in ("/admin/reviews/criterion/", ADD_URL):
        response = client.get(path)
        assert response.status_code == 302
        assert response["Location"].startswith("/admin/login/")


# top_criteria and the featured review


@pytest.mark.django_db
def test_top_criteria_highest_first_ties_in_criterion_order() -> None:
    """The 3 best scored criteria come highest first; a tie follows criterion order."""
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

    assert [(gauge.slug, gauge.score) for gauge in top] == [
        ("animation", 9),
        ("jouabilite", 9),
        ("bande-son", 8),
    ]


@pytest.mark.django_db
def test_top_criteria_skips_not_applicable_and_may_be_shorter() -> None:
    """Not applicable criteria never count; fewer scored criteria give a shorter list."""
    review = reviews_services.create_review(
        game_id=_game(), scores={"graphismes": 5, "animation": None}
    )

    top = reviews_services.top_criteria(review_id=review.pk)

    assert [(gauge.slug, gauge.score) for gauge in top] == [("graphismes", 5)]


@pytest.mark.django_db
def test_home_featured_shows_its_three_best_criteria(client: Client) -> None:
    """The featured review lists its 3 best criteria; grid cards list none."""
    reviews_services.create_review(
        game_id=_game("Ancien"), scores={"graphismes": 10}, published_on=date(2026, 1, 1)
    )
    reviews_services.create_review(
        game_id=_game("Vedette"),
        scores={"graphismes": 3, "animation": 9, "bande-son": 8, "jouabilite": 7},
        published_on=date(2026, 6, 1),
    )

    html = client.get("/").content.decode()

    assert html.count('class="criteria featured-criteria"') == 1
    assert html.count('<div class="criterion">') == 3
    assert html.index("Animation") < html.index("Bande-son") < html.index("Jouabilité")
    assert '<dt class="label">Graphismes</dt>' not in html


@pytest.mark.django_db
def test_home_without_reviews_has_no_featured_criteria(client: Client) -> None:
    """With no review, the home page renders without a criteria list."""
    html = client.get("/").content.decode()

    assert "featured-criteria" not in html


# weights


def _weight_dt(name: str, weight: int) -> str:
    """Return the criterion <dt> the templates print for a weight above 1."""
    return (
        f'<dt class="label">{name} <span class="criterion-weight" aria-hidden="true">'
        f'×{weight}</span><span class="sr-only">, coefficient {weight}</span></dt>'
    )


def _set_weight(slug: str, weight: int) -> None:
    """Change a criterion's weight directly, without recomputing any score."""
    Criterion.objects.filter(slug=slug).update(weight=weight)


def _score(review_id: int) -> Decimal:
    """Return a review's stored score."""
    return Review.objects.get(pk=review_id).score


def test_compute_score_weighted_mean() -> None:
    """Each scored criterion counts as many times as its weight."""
    score = reviews_services.compute_score(values=[9, 9, 9, 4, 7, 5], weights=SEEDED_WEIGHTS)

    # (9 + 9 + 9 + 4 * 3 + 7 + 5 * 2) / 9 = 6.222...
    assert score == Decimal("6.2")
    assert score.as_tuple().exponent == -1


def test_compute_score_excludes_not_applicable_with_its_weight() -> None:
    """A None value drops out of the mean together with its weight."""
    assert reviews_services.compute_score(values=[None, 8], weights=[3, 1]) == Decimal("8.0")
    # (4 * 3 + 9) / 4 = 5.25, rounded half up; the weight 2 of the N/A value is not counted.
    assert reviews_services.compute_score(values=[4, None, 9], weights=[3, 2, 1]) == Decimal("5.3")


@pytest.mark.parametrize(
    ("values", "weights", "expected"),
    [
        ([7, 8], [1, 1], Decimal("7.5")),
        ([7, 8], [1, 3], Decimal("7.8")),
        ([7, 8], [3, 1], Decimal("7.3")),
        ([0, 10], [10, 1], Decimal("0.9")),
        ([10, 0], [10, 1], Decimal("9.1")),
        ([0, 0], [10, 10], Decimal("0.0")),
        ([10, 10], [1, 10], Decimal("10.0")),
        ([6], [10], Decimal("6.0")),
    ],
)
def test_compute_score_explicit_weights(
    values: list[int], weights: list[int], expected: Decimal
) -> None:
    """Explicit weights give the weighted mean, rounded half up to one decimal."""
    assert reviews_services.compute_score(values=values, weights=weights) == expected


def test_compute_score_accepts_generator_weights() -> None:
    """Weights may be any iterable, a one-shot generator included."""
    weights = (weight for weight in (1, 3))

    assert reviews_services.compute_score(values=[7, 8], weights=weights) == Decimal("7.8")


@pytest.mark.parametrize(
    ("values", "weights"),
    [([7, 8], [1]), ([7], [1, 2]), ([None], []), ([], [1])],
)
def test_compute_score_rejects_a_length_mismatch(
    values: list[int | None], weights: list[int]
) -> None:
    """Values and weights of different lengths raise ValueError."""
    with pytest.raises(ValueError):
        reviews_services.compute_score(values=values, weights=weights)


def test_compute_score_weighted_with_nothing_scored_is_rejected() -> None:
    """With weights but every value N/A, compute_score raises the French ValidationError."""
    with pytest.raises(ValidationError) as error:
        reviews_services.compute_score(values=[None, None], weights=[3, 2])

    assert error.value.messages == [AT_LEAST_ONE]


@pytest.mark.django_db
def test_migration_seeded_the_weights() -> None:
    """Migration 0003 gives jouabilite 3, tenue-dans-le-temps 2 and the others 1."""
    assert list(Criterion.objects.values_list("slug", "weight")) == list(
        zip(SLUGS, SEEDED_WEIGHTS, strict=True)
    )


@pytest.mark.django_db
def test_migration_recomputes_existing_scores() -> None:
    """Migration 0003's data step sets the weights and turns stored scores into weighted means."""
    Criterion.objects.update(weight=1)
    review = reviews_services.create_review(
        game_id=_game(), scores={"jouabilite": 4, "graphismes": 8, "tenue-dans-le-temps": 2}
    )
    unscored = reviews_services.create_review(game_id=_game("Vide"), scores={"jouabilite": 6})
    CriterionScore.objects.filter(review_id=unscored.pk).update(score=None)
    assert _score(review.pk) == Decimal("4.7")

    migration = importlib.import_module("modules.reviews.migrations.0003_criterion_weight")
    migration.weigh_and_recompute(django_apps, None)

    assert list(Criterion.objects.values_list("weight", flat=True)) == SEEDED_WEIGHTS
    # (4 * 3 + 8 + 2 * 2) / 6 = 4.0
    assert _score(review.pk) == Decimal("4.0")
    assert _score(unscored.pk) == Decimal("6.0")


@pytest.mark.django_db
def test_create_review_uses_the_criterion_weights() -> None:
    """create_review stores the weighted mean of the given criteria."""
    review = reviews_services.create_review(
        game_id=_game(), scores=dict(zip(SLUGS, [9, 9, 9, 4, 7, 5], strict=True))
    )

    assert review.score == Decimal("6.2")
    assert _score(review.pk) == Decimal("6.2")


@pytest.mark.django_db
def test_create_review_drops_a_not_applicable_weighted_criterion() -> None:
    """A weighted criterion left N/A does not weigh on the score."""
    review = reviews_services.create_review(
        game_id=_game(),
        scores={"jouabilite": None, "graphismes": 8, "tenue-dans-le-temps": 5},
    )

    # (8 + 5 * 2) / 3 = 6.0
    assert review.score == Decimal("6.0")


@pytest.mark.django_db
def test_recompute_score_follows_a_new_weight() -> None:
    """recompute_score reads the criterion's current weight."""
    review = reviews_services.create_review(
        game_id=_game(), scores={"jouabilite": 4, "graphismes": 8}
    )
    assert review.score == Decimal("5.0")

    _set_weight("jouabilite", 1)

    assert reviews_services.recompute_score(review_id=review.pk) == Decimal("6.0")
    assert _score(review.pk) == Decimal("6.0")


@pytest.mark.django_db
def test_recompute_all_scores_after_a_weight_change() -> None:
    """recompute_all_scores updates every review to the new weights and returns their count."""
    first = reviews_services.create_review(
        game_id=_game("Un"), scores={"jouabilite": 4, "graphismes": 8}
    )
    second = reviews_services.create_review(
        game_id=_game("Deux"), scores={"jouabilite": 10, "bande-son": 2}
    )
    untouched = reviews_services.create_review(
        game_id=_game("Trois"), scores={"graphismes": 3, "animation": 4}
    )
    assert (first.score, second.score, untouched.score) == (
        Decimal("5.0"),
        Decimal("8.0"),
        Decimal("3.5"),
    )

    _set_weight("jouabilite", 1)

    assert reviews_services.recompute_all_scores() == 3
    assert _score(first.pk) == Decimal("6.0")
    assert _score(second.pk) == Decimal("6.0")
    assert _score(untouched.pk) == Decimal("3.5")


@pytest.mark.django_db
def test_recompute_all_scores_without_reviews_returns_zero() -> None:
    """With no review, recompute_all_scores does nothing and returns 0."""
    assert reviews_services.recompute_all_scores() == 0


@pytest.mark.django_db
@pytest.mark.parametrize("weight", [1, 10])
def test_criterion_weight_bounds_1_and_10_are_valid(weight: int) -> None:
    """Weights 1 and 10 pass model validation."""
    Criterion(name="Multijoueur", slug="multijoueur", weight=weight).full_clean()


@pytest.mark.django_db
@pytest.mark.parametrize("weight", [0, 11])
def test_criterion_weight_out_of_range_fails_validation(weight: int) -> None:
    """Weights 0 and 11 fail model validation on the weight field."""
    with pytest.raises(ValidationError) as error:
        Criterion(name="Multijoueur", slug="multijoueur", weight=weight).full_clean()

    assert "weight" in error.value.message_dict


@pytest.mark.django_db
@pytest.mark.parametrize("weight", [0, 11])
def test_criterion_weight_out_of_range_is_refused_by_the_database(weight: int) -> None:
    """The database CheckConstraint refuses weights 0 and 11 written past validation."""
    with pytest.raises(IntegrityError), transaction.atomic():
        _set_weight("graphismes", weight)

    assert Criterion.objects.get(slug="graphismes").weight == 1


@pytest.mark.django_db
def test_review_criteria_carry_the_weights() -> None:
    """review_criteria gives each criterion its weight, scored or not."""
    review = reviews_services.create_review(game_id=_game(), scores={"graphismes": 6})

    gauges = reviews_services.review_criteria(review_id=review.pk)

    assert [(gauge.slug, gauge.weight) for gauge in gauges] == list(
        zip(SLUGS, SEEDED_WEIGHTS, strict=True)
    )


@pytest.mark.django_db
def test_top_criteria_carry_the_weights() -> None:
    """top_criteria gives each returned criterion its weight; weights do not change the order."""
    review = reviews_services.create_review(
        game_id=_game(),
        scores={"graphismes": 9, "jouabilite": 8, "tenue-dans-le-temps": 7, "animation": 2},
    )

    top = reviews_services.top_criteria(review_id=review.pk)

    assert top == [
        reviews_services.CriterionGauge(name="Graphismes", slug="graphismes", score=9, weight=1),
        reviews_services.CriterionGauge(name="Jouabilité", slug="jouabilite", score=8, weight=3),
        reviews_services.CriterionGauge(
            name="Tenue dans le temps", slug="tenue-dans-le-temps", score=7, weight=2
        ),
    ]


@pytest.mark.django_db
def test_game_page_shows_the_criterion_weights(client: Client) -> None:
    """The game page marks weighted criteria with ×N and a coefficient for screen readers."""
    game_id = _game()
    reviews_services.create_review(game_id=game_id, scores={"jouabilite": 8, "graphismes": 6})

    html = client.get(f"/jeux/{game_id}/").content.decode()

    assert _weight_dt("Jouabilité", 3) in html
    assert _weight_dt("Tenue dans le temps", 2) in html
    assert html.count('class="criterion-weight"') == 2
    assert html.count(", coefficient ") == 2
    for name in ("Graphismes", "Animation", "Bande-son", "Durée de vie"):
        assert f'<dt class="label">{name}</dt>' in html


@pytest.mark.django_db
def test_game_page_shows_a_weight_of_10(client: Client) -> None:
    """A criterion weighted 10 shows ×10 and coefficient 10."""
    _set_weight("graphismes", 10)
    game_id = _game()
    reviews_services.create_review(game_id=game_id, scores={"graphismes": 6})

    html = client.get(f"/jeux/{game_id}/").content.decode()

    assert _weight_dt("Graphismes", 10) in html


@pytest.mark.django_db
def test_home_featured_shows_the_criterion_weights(client: Client) -> None:
    """A weighted criterion among the featured three shows ×3; weight-1 criteria show none."""
    reviews_services.create_review(
        game_id=_game(),
        scores={"jouabilite": 9, "graphismes": 8, "animation": 7, "bande-son": 2},
    )

    html = client.get("/").content.decode()

    assert _weight_dt("Jouabilité", 3) in html
    assert html.count('class="criterion-weight"') == 1
    assert html.count(", coefficient 3") == 1
    assert '<dt class="label">Graphismes</dt>' in html
    assert '<dt class="label">Animation</dt>' in html


@pytest.mark.django_db
def test_home_featured_with_only_weight_1_criteria_shows_no_weight(client: Client) -> None:
    """When the featured three all weigh 1, no weight mark is shown."""
    reviews_services.create_review(
        game_id=_game(),
        scores={"graphismes": 9, "animation": 8, "bande-son": 7, "jouabilite": 2},
    )

    html = client.get("/").content.decode()

    assert html.count('<div class="criterion">') == 3
    assert "criterion-weight" not in html
    assert "coefficient" not in html


def _criterion_data(criterion: Criterion, **changes: str) -> dict[str, str]:
    """Build the POST data of the criterion change form, with some fields changed."""
    data = {
        "name": criterion.name,
        "slug": criterion.slug,
        "position": str(criterion.position),
        "weight": str(criterion.weight),
        "_save": "Enregistrer",
    }
    return {**data, **changes}


def _changelist_data(weights: dict[str, str]) -> dict[str, str]:
    """Build the POST data of the criterion changelist, with some weights changed by slug."""
    criteria = list(Criterion.objects.all())
    data = {
        "form-TOTAL_FORMS": str(len(criteria)),
        "form-INITIAL_FORMS": str(len(criteria)),
        "form-MIN_NUM_FORMS": "0",
        "form-MAX_NUM_FORMS": "1000",
        "_save": "Enregistrer",
    }
    for index, criterion in enumerate(criteria):
        data[f"form-{index}-id"] = str(criterion.pk)
        data[f"form-{index}-position"] = str(criterion.position)
        data[f"form-{index}-weight"] = weights.get(criterion.slug, str(criterion.weight))
    return data


@pytest.mark.django_db
def test_admin_criterion_change_form_weight_recomputes_scores(client: Client) -> None:
    """Changing a weight in the criterion change form recomputes every review's score."""
    review = reviews_services.create_review(
        game_id=_game(), scores={"jouabilite": 4, "graphismes": 8}
    )
    other = reviews_services.create_review(
        game_id=_game("Autre"), scores={"jouabilite": 10, "bande-son": 2}
    )
    criterion = Criterion.objects.get(slug="jouabilite")
    _superuser(client)

    response = client.post(
        f"/admin/reviews/criterion/{criterion.pk}/change/",
        _criterion_data(criterion, weight="1"),
    )

    assert response.status_code == 302
    assert Criterion.objects.get(slug="jouabilite").weight == 1
    assert _score(review.pk) == Decimal("6.0")
    assert _score(other.pk) == Decimal("6.0")


@pytest.mark.django_db
def test_admin_criterion_change_without_new_weight_keeps_scores(client: Client) -> None:
    """Saving a criterion with its weight unchanged does not recompute the scores."""
    review = reviews_services.create_review(game_id=_game(), scores={"jouabilite": 4})
    Review.objects.filter(pk=review.pk).update(score=Decimal("9.9"))
    criterion = Criterion.objects.get(slug="jouabilite")
    _superuser(client)

    response = client.post(
        f"/admin/reviews/criterion/{criterion.pk}/change/",
        _criterion_data(criterion, position="7"),
    )

    assert response.status_code == 302
    assert Criterion.objects.get(slug="jouabilite").position == 7
    assert _score(review.pk) == Decimal("9.9")


@pytest.mark.django_db
def test_admin_criterion_changelist_weight_recomputes_scores(client: Client) -> None:
    """Changing a weight through the changelist's editable column recomputes the scores."""
    review = reviews_services.create_review(
        game_id=_game(), scores={"jouabilite": 4, "graphismes": 8}
    )
    _superuser(client)

    response = client.post("/admin/reviews/criterion/", _changelist_data({"graphismes": "5"}))

    assert response.status_code == 302
    assert Criterion.objects.get(slug="graphismes").weight == 5
    # (4 * 3 + 8 * 5) / 8 = 6.5
    assert _score(review.pk) == Decimal("6.5")


@pytest.mark.django_db
def test_admin_criterion_changelist_shows_the_weight_column(client: Client) -> None:
    """The criterion changelist has an editable weight input per criterion."""
    _superuser(client)

    html = client.get("/admin/reviews/criterion/").content.decode()

    for index in range(len(SLUGS)):
        assert f'name="form-{index}-weight"' in html
    assert "Poids" in html


@pytest.mark.django_db
@pytest.mark.parametrize("bad", ["0", "11"])
def test_admin_criterion_change_form_rejects_an_out_of_range_weight(
    client: Client, bad: str
) -> None:
    """A weight outside 1-10 is refused by the change form; weight and scores are kept."""
    review = reviews_services.create_review(
        game_id=_game(), scores={"jouabilite": 4, "graphismes": 8}
    )
    criterion = Criterion.objects.get(slug="jouabilite")
    _superuser(client)

    response = client.post(
        f"/admin/reviews/criterion/{criterion.pk}/change/",
        _criterion_data(criterion, weight=bad),
    )

    assert response.status_code == 200
    assert "weight" in response.context["adminform"].form.errors
    assert Criterion.objects.get(slug="jouabilite").weight == 3
    assert _score(review.pk) == Decimal("5.0")


@pytest.mark.django_db
@pytest.mark.parametrize("bad", ["0", "11"])
def test_admin_criterion_changelist_rejects_an_out_of_range_weight(
    client: Client, bad: str
) -> None:
    """A weight outside 1-10 is refused by the changelist; weight and scores are kept."""
    review = reviews_services.create_review(
        game_id=_game(), scores={"jouabilite": 4, "graphismes": 8}
    )
    _superuser(client)

    response = client.post("/admin/reviews/criterion/", _changelist_data({"graphismes": bad}))

    assert response.status_code == 200
    assert Criterion.objects.get(slug="graphismes").weight == 1
    assert _score(review.pk) == Decimal("5.0")


@pytest.mark.django_db
def test_admin_criterion_add_form_accepts_a_weight(client: Client) -> None:
    """A new criterion can be added with a weight, without touching existing scores."""
    review = reviews_services.create_review(game_id=_game(), scores={"jouabilite": 4})
    _superuser(client)

    response = client.post(
        "/admin/reviews/criterion/add/",
        {
            "name": "Multijoueur",
            "slug": "multijoueur",
            "position": "7",
            "weight": "4",
            "_save": "Enregistrer",
        },
    )

    assert response.status_code == 302
    assert Criterion.objects.get(slug="multijoueur").weight == 4
    assert _score(review.pk) == Decimal("4.0")


@pytest.mark.django_db
def test_migration_rollback_restores_plain_means() -> None:
    """Migration 0003's reverse step turns stored weighted scores back into plain means."""
    review = reviews_services.create_review(
        game_id=_game(), scores={"jouabilite": 4, "graphismes": 9}
    )
    assert _score(review.pk) == Decimal("5.3")  # (4 * 3 + 9) / 4 = 5.25

    migration = importlib.import_module("modules.reviews.migrations.0003_criterion_weight")
    migration.unweigh(django_apps, None)

    assert _score(review.pk) == Decimal("6.5")  # (4 + 9) / 2


@pytest.mark.parametrize("weights", [[0, 1], [1, -1]])
def test_compute_score_rejects_a_weight_below_1(weights: list[int]) -> None:
    """A weight below 1 is a programming error, refused before any division."""
    with pytest.raises(ValueError, match="at least 1"):
        reviews_services.compute_score(values=[5, 6], weights=weights)


@pytest.mark.django_db
def test_recompute_all_scores_skips_a_review_with_nothing_scored() -> None:
    """A review left with no scored criterion keeps its score instead of failing the batch."""
    scored = reviews_services.create_review(game_id=_game(), scores={"graphismes": 8})
    empty = reviews_services.create_review(game_id=_game("Vide"), scores={"animation": 6})
    CriterionScore.objects.filter(review_id=empty.pk).update(score=None)
    Criterion.objects.filter(slug="graphismes").update(weight=2)

    assert reviews_services.recompute_all_scores() == 1
    assert _score(scored.pk) == Decimal("8.0")
    assert _score(empty.pk) == Decimal("6.0")
