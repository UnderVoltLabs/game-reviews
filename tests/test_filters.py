from datetime import date
from pathlib import Path

import pytest
from django.test import Client

from modules.filters import services as filters_services
from modules.filters.forms import SORT_LABELS, FilterForm
from modules.games import services as games_services
from modules.reviews import services as reviews_services

EMPTY_TEXT = "Aucune review ne correspond à ces filtres."
URL = "/filtres/"
HTMX = {"HX-Request": "true"}


def _review(title: str, platform: str, score: int, published_on: date) -> None:
    """Create a game and one review for it."""
    game = games_services.create_game(title=title, platform=platform)
    reviews_services.create_review(
        game_id=game.pk, scores={"jouabilite": score}, published_on=published_on
    )


def _seed() -> None:
    """Create four reviews over two platforms."""
    _review("Alpha", "PC", 3, date(2026, 1, 1))
    _review("Bravo", "PC", 7, date(2026, 2, 1))
    _review("Charlie", "Switch", 10, date(2026, 3, 1))
    _review("Delta", "Switch", 0, date(2026, 4, 1))


def _titles(
    *,
    platform: str | None = None,
    min_score: int | None = None,
    max_score: int | None = None,
    sort: str = "recent",
    limit: int = 100,
) -> list[str]:
    """Return the titles of the filtered cards."""
    cards = reviews_services.filtered_review_cards(
        platform=platform, min_score=min_score, max_score=max_score, sort=sort, limit=limit
    )
    return [card.game_title for card in cards]


# games services


@pytest.mark.django_db
def test_list_platforms_is_distinct_and_sorted() -> None:
    """Platforms are returned once each, sorted."""
    games_services.create_game(title="A", platform="Switch")
    games_services.create_game(title="B", platform="PC")
    games_services.create_game(title="C", platform="Switch")

    assert games_services.list_platforms() == ["PC", "Switch"]


@pytest.mark.django_db
def test_list_platforms_empty() -> None:
    """With no game, there is no platform."""
    assert games_services.list_platforms() == []


@pytest.mark.django_db
def test_game_ids_for_platform_only_that_platform() -> None:
    """Only the ids of the games on the platform are returned."""
    pc = games_services.create_game(title="A", platform="PC")
    games_services.create_game(title="B", platform="Switch")

    assert games_services.game_ids_for_platform(platform="PC") == [pc.pk]
    assert games_services.game_ids_for_platform(platform="Xbox") == []


# reviews services


@pytest.mark.django_db
def test_filtered_by_platform() -> None:
    """Only reviews of games on the platform are returned."""
    _seed()

    assert _titles(platform="PC") == ["Bravo", "Alpha"]


@pytest.mark.django_db
def test_filtered_by_min_score() -> None:
    """The minimum score is inclusive."""
    _seed()

    assert _titles(min_score=7, sort="score_asc") == ["Bravo", "Charlie"]


@pytest.mark.django_db
def test_filtered_by_max_score() -> None:
    """The maximum score is inclusive."""
    _seed()

    assert _titles(max_score=3, sort="score_asc") == ["Delta", "Alpha"]


@pytest.mark.django_db
def test_filtered_by_both_bounds_inclusive() -> None:
    """Both bounds are inclusive, and a 0 minimum is not ignored."""
    _seed()

    assert _titles(min_score=3, max_score=7, sort="score_desc") == ["Bravo", "Alpha"]
    assert _titles(min_score=0, max_score=0) == ["Delta"]
    assert _titles(min_score=10, max_score=10) == ["Charlie"]


@pytest.mark.django_db
def test_filtered_combines_platform_and_score() -> None:
    """Platform and score filters apply together."""
    _seed()

    assert _titles(platform="Switch", min_score=5) == ["Charlie"]


@pytest.mark.django_db
def test_filtered_sorts() -> None:
    """The three sort keys order the cards."""
    _seed()

    assert _titles(sort="recent") == ["Delta", "Charlie", "Bravo", "Alpha"]
    assert _titles(sort="score_desc") == ["Charlie", "Bravo", "Alpha", "Delta"]
    assert _titles(sort="score_asc") == ["Delta", "Alpha", "Bravo", "Charlie"]


@pytest.mark.django_db
def test_filtered_unknown_sort_falls_back_to_recent() -> None:
    """An unknown sort key behaves like `recent`."""
    _seed()

    assert _titles(sort="nope") == _titles(sort="recent")


@pytest.mark.django_db
def test_filtered_limit_keeps_the_first_cards_of_the_sort() -> None:
    """The limit returns at most that many cards, the first ones in the requested order."""
    _seed()

    assert _titles(sort="recent", limit=2) == ["Delta", "Charlie"]
    assert _titles(sort="score_desc", limit=2) == ["Charlie", "Bravo"]
    assert _titles(sort="score_asc", limit=2) == ["Delta", "Alpha"]
    assert _titles(limit=10) == ["Delta", "Charlie", "Bravo", "Alpha"]


@pytest.mark.django_db
def test_search_caps_results_at_max_results() -> None:
    """With 61 reviews, search returns MAX_RESULTS (60) cards."""
    assert filters_services.MAX_RESULTS == 60
    game = games_services.create_game(title="Jeu", platform="PC")
    for _ in range(61):
        reviews_services.create_review(game_id=game.pk, scores={"jouabilite": 5})

    assert len(filters_services.search({}).cards) == 60


@pytest.mark.django_db
def test_view_shows_cap_notice_only_at_the_cap(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cap notice shows when the cap is reached, not below it."""
    monkeypatch.setattr(filters_services, "MAX_RESULTS", 3)
    notice = "Seules les 3 premières reviews sont affichées : affinez les filtres."
    game = games_services.create_game(title="Jeu", platform="PC")
    for _ in range(2):
        reviews_services.create_review(game_id=game.pk, scores={"jouabilite": 5})

    assert notice not in client.get(URL).content.decode()

    reviews_services.create_review(game_id=game.pk, scores={"jouabilite": 5})
    assert notice in client.get(URL).content.decode()
    assert notice in client.get(URL, headers=HTMX).content.decode()

    reviews_services.create_review(game_id=game.pk, scores={"jouabilite": 5})
    html = client.get(URL).content.decode()
    assert notice in html
    assert html.count('class="score-disc') >= 3


@pytest.mark.django_db
@pytest.mark.parametrize("headers", [{}, HTMX])
def test_view_varies_on_hx_request(client: Client, headers: dict[str, str]) -> None:
    """Full page and fragment responses both carry Vary: HX-Request."""
    response = client.get(URL, headers=headers)

    assert "HX-Request" in response["Vary"]


@pytest.mark.django_db
def test_filtered_platform_without_reviews() -> None:
    """A platform with no review gives an empty list."""
    _seed()
    games_services.create_game(title="Sans review", platform="Xbox")

    assert _titles(platform="Xbox") == []
    assert _titles(platform="Inconnue") == []


@pytest.mark.django_db
def test_platform_scores_weighted_by_reviews() -> None:
    """The average is weighted by reviews over all games of a platform."""
    first = games_services.create_game(title="A", platform="PC")
    second = games_services.create_game(title="B", platform="PC")
    for score in (10, 10, 10):
        reviews_services.create_review(game_id=first.pk, scores={"jouabilite": score})
    reviews_services.create_review(game_id=second.pk, scores={"jouabilite": 2})

    [row] = reviews_services.platform_scores()

    assert row.platform == "PC"
    assert row.review_count == 4
    assert row.average_score == pytest.approx(8.0)


@pytest.mark.django_db
def test_platform_scores_sorted_by_platform() -> None:
    """Results are sorted by platform name, with the right counts."""
    _seed()

    rows = reviews_services.platform_scores()

    assert [row.platform for row in rows] == ["PC", "Switch"]
    assert [row.review_count for row in rows] == [2, 2]
    assert [row.average_score for row in rows] == [pytest.approx(5.0), pytest.approx(5.0)]


@pytest.mark.django_db
def test_platform_scores_ignores_games_without_reviews() -> None:
    """A platform whose games have no review is absent."""
    games_services.create_game(title="A", platform="PC")

    assert reviews_services.platform_scores() == []


@pytest.mark.django_db
def test_platform_scores_empty() -> None:
    """With no review, the list is empty."""
    assert reviews_services.platform_scores() == []


# filters services and form


@pytest.mark.django_db
def test_search_valid_returns_cards() -> None:
    """A valid query returns the matching cards."""
    _seed()

    found = filters_services.search({"plateforme": "PC", "note_min": "5", "tri": "score_desc"})

    assert found.form.is_valid()
    assert [card.game_title for card in found.cards] == ["Bravo"]


@pytest.mark.django_db
def test_search_empty_returns_everything() -> None:
    """Without filters, all reviews are returned."""
    _seed()

    assert len(filters_services.search({}).cards) == 4


@pytest.mark.django_db
def test_search_accepts_bounds_0_and_10() -> None:
    """Scores 0 and 10 are valid bounds."""
    _seed()

    found = filters_services.search({"note_min": "0", "note_max": "10"})

    assert found.form.is_valid()
    assert len(found.cards) == 4


@pytest.mark.django_db
@pytest.mark.parametrize(
    "data",
    [
        {"plateforme": "Inconnue"},
        {"note_min": "-1"},
        {"note_min": "11"},
        {"note_max": "-1"},
        {"note_max": "11"},
        {"note_min": "abc"},
        {"note_max": "abc"},
        {"tri": "nope"},
    ],
)
def test_search_invalid_gives_errors_and_no_cards(data: dict[str, str]) -> None:
    """An invalid field makes the form invalid and returns no cards."""
    _seed()

    found = filters_services.search(data)

    assert not found.form.is_valid()
    assert found.cards == []


@pytest.mark.django_db
def test_search_min_above_max_gives_french_error() -> None:
    """A minimum above the maximum is rejected with a French message."""
    _seed()

    found = filters_services.search({"note_min": "8", "note_max": "2"})

    assert found.cards == []
    assert found.form.non_field_errors() == [
        "La note minimale ne peut pas dépasser la note maximale."
    ]


@pytest.mark.django_db
def test_empty_form_is_unbound_with_platform_choices() -> None:
    """The empty form is unbound and offers the known platforms."""
    games_services.create_game(title="A", platform="PC")

    form = filters_services.empty_form()

    assert not form.is_bound
    assert 'value="PC"' in str(form["plateforme"])
    assert 'value="Xbox"' not in str(form["plateforme"])


# views


@pytest.mark.django_db
def test_full_page_for_normal_request(client: Client) -> None:
    """A normal GET renders the full page."""
    _seed()

    response = client.get(URL)
    html = response.content.decode()

    assert response.status_code == 200
    assert "<html" in html
    assert 'id="resultats"' in html
    assert "Alpha" in html


@pytest.mark.django_db
def test_fragment_for_htmx_request(client: Client) -> None:
    """An HTMX GET renders the fragment only."""
    _seed()

    response = client.get(URL, {"plateforme": "Switch"}, headers=HTMX)
    html = response.content.decode()

    assert response.status_code == 200
    assert "<html" not in html
    assert "Charlie" in html
    assert "Alpha" not in html


@pytest.mark.django_db
def test_post_is_refused(client: Client) -> None:
    """The view only accepts GET."""
    assert client.post(URL).status_code == 405


@pytest.mark.django_db
def test_empty_state_when_nothing_matches(client: Client) -> None:
    """The empty state text shows when no review matches."""
    _seed()

    html = client.get(URL, {"note_min": "10", "plateforme": "PC"}).content.decode()

    assert EMPTY_TEXT in html


@pytest.mark.django_db
def test_filtered_cards_show_right_titles(client: Client) -> None:
    """Only the games matching the score range are listed."""
    _seed()

    html = client.get(URL, {"note_min": "7", "note_max": "10"}).content.decode()

    assert "Bravo" in html
    assert "Charlie" in html
    assert "Alpha" not in html
    assert "Delta" not in html


@pytest.mark.django_db
@pytest.mark.parametrize(
    "params",
    [
        {"plateforme": "Inconnue"},
        {"note_min": "-1"},
        {"note_min": "11"},
        {"note_max": "abc"},
        {"tri": "nope"},
        {"note_min": "9", "note_max": "1"},
    ],
)
@pytest.mark.parametrize("headers", [{}, HTMX])
def test_invalid_filters_return_200_with_error(
    client: Client, params: dict[str, str], headers: dict[str, str]
) -> None:
    """Invalid filters give a 200 with an error and no cards, never a 500."""
    _seed()

    response = client.get(URL, params, headers=headers)
    html = response.content.decode()

    assert response.status_code == 200
    assert 'role="alert"' in html
    assert EMPTY_TEXT not in html
    for title in ("Alpha", "Bravo", "Charlie", "Delta"):
        assert title not in html


@pytest.mark.django_db
def test_min_above_max_shows_french_error(client: Client) -> None:
    """The view prints the min/max error in French."""
    _seed()

    html = client.get(URL, {"note_min": "9", "note_max": "1"}).content.decode()

    assert "La note minimale ne peut pas dépasser la note maximale." in html


@pytest.mark.django_db
def test_results_escape_game_title(client: Client) -> None:
    """A game title containing a script tag is escaped in the results."""
    _review("<script>alert(1)</script>", "PC", 5, date(2026, 5, 1))

    html = client.get(URL).content.decode()
    fragment = client.get(URL, headers=HTMX).content.decode()

    for content in (html, fragment):
        assert "<script>alert(1)</script>" not in content
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in content


@pytest.mark.django_db
def test_home_shows_filter_section_without_htmx(client: Client) -> None:
    """The home page keeps its featured review and shows a static filter form."""
    _seed()

    html = client.get("/").content.decode()

    assert 'id="banc-essai"' in html
    assert "Delta" in html
    assert "Trier et filtrer" in html
    assert 'hx-get="/filtres/formulaire/"' in html
    assert 'hx-trigger="load"' in html
    assert 'href="/filtres/"' in html
    assert 'hx-get="/filtres/"' not in html


@pytest.mark.django_db
def test_form_fragment_view(client: Client) -> None:
    """The form fragment answers 200 with a form posting to /filtres/ and no hx-get on it."""
    games_services.create_game(title="A", platform="PC")

    response = client.get("/filtres/formulaire/")
    html = response.content.decode()

    assert response.status_code == 200
    assert 'action="/filtres/"' in html
    assert 'hx-get="/filtres/"' not in html
    assert 'value="PC"' in html
    assert "<html" not in html


@pytest.mark.django_db
def test_form_fragment_refuses_post(client: Client) -> None:
    """The form fragment only accepts GET."""
    assert client.post("/filtres/formulaire/").status_code == 405


@pytest.mark.django_db
def test_form_sort_choices_match_sort_keys() -> None:
    """The form's `tri` choices are exactly the reviews sort keys, in order."""
    keys = [str(option.data["value"]) for option in FilterForm()["tri"]]

    assert keys == list(reviews_services.SORT_KEYS)
    assert set(SORT_LABELS) == set(reviews_services.SORT_KEYS)


def test_reviews_module_does_not_import_filters() -> None:
    """No source file of the reviews module mentions the filters module."""
    root = Path(reviews_services.__file__).parent
    sources = [path for path in root.rglob("*.py") if "migrations" not in path.parts]

    assert sources
    for path in sources:
        text = path.read_text()
        assert "modules.filters" not in text, path
        assert "import filters" not in text, path
