"""Filters: the filtered cards, the HTMX results with their out-of-band switcher, and errors."""

import re
from datetime import date

import pytest
from django.test import Client

from modules.games import services as games_services
from modules.reviews import services as reviews_services

URL = "/filtres/"
HTMX = {"HX-Request": "true"}


def _review(title: str, platform: str, scores: dict[str, int | None], published_on: date) -> None:
    """Create a game and one review for it."""
    game_id = games_services.create_game(title=title, platform=platform).pk
    reviews_services.create_review(game_id=game_id, scores=scores, published_on=published_on)


def _seed() -> None:
    """Create four reviews over two platforms, scored 3, 7, 10 and 0."""
    _review("Alpha", "PC", {"jouabilite": 3}, date(2026, 1, 1))
    _review("Bravo", "PC", {"jouabilite": 7}, date(2026, 2, 1))
    _review("Charlie", "Switch", {"jouabilite": 10}, date(2026, 3, 1))
    _review("Delta", "Switch", {"jouabilite": 0}, date(2026, 4, 1))


def _titles(
    *, platform: str | None = None, min_score: int | None = None, max_score: int | None = None
) -> list[str]:
    """Return the titles of the filtered cards, best score first."""
    cards = reviews_services.filtered_review_cards(
        platform=platform, min_score=min_score, max_score=max_score, sort="score_desc", limit=100
    )
    return [card.game_title for card in cards]


def _switcher_navs(html: str) -> list[str]:
    """Return the opening tags of every language switcher <nav> in the markup."""
    return re.findall(r'<nav\b[^>]*\bid="lang-switch"[^>]*>', html)


def _switcher_hrefs(html: str) -> dict[str, str]:
    """Map each language code of the language switcher to the href of its link."""
    match = re.search(r'<nav\b[^>]*\bid="lang-switch"[^>]*>(.*?)</nav>', html, re.S)
    assert match is not None
    links = re.findall(r'<a\b[^>]*\bhref="([^"]*)"[^>]*\bhreflang="([^"]*)"', match.group(1))
    return {code: href for href, code in links}


@pytest.mark.django_db
def test_filtered_review_cards_platform_bounds_and_sort() -> None:
    """Platform and inclusive bounds filter the cards (a 0 minimum counts); best score first."""
    _seed()

    assert _titles() == ["Charlie", "Bravo", "Alpha", "Delta"]
    assert _titles(platform="PC") == ["Bravo", "Alpha"]
    assert _titles(min_score=3, max_score=7) == ["Bravo", "Alpha"]
    assert _titles(min_score=0, max_score=0) == ["Delta"]
    assert _titles(platform="Switch", min_score=5) == ["Charlie"]


@pytest.mark.django_db
def test_a_decimal_score_is_filtered_by_its_whole_unit() -> None:
    """A 7.5 review is kept by note_min=7 and note_max=7, dropped by 6 and 8."""
    _review("Demi", "PC", {"graphismes": 7, "bande-son": 8}, date(2026, 5, 1))

    assert _titles(min_score=7, max_score=7) == ["Demi"]
    assert _titles(max_score=6) == []
    assert _titles(min_score=8) == []


@pytest.mark.django_db
def test_full_page_has_one_switcher_and_no_out_of_band_swap(client: Client) -> None:
    """A normal GET renders the full page, with the header switcher only."""
    _seed()

    response = client.get(URL, {"plateforme": "PC"})

    html = response.content.decode()
    assert response.status_code == 200
    assert "<html" in html
    assert "Bravo" in html
    assert len(_switcher_navs(html)) == 1
    assert "hx-swap-oob" not in html
    assert "HX-Request" in response["Vary"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("path", "current", "other", "other_href"),
    [
        ("/filtres/?plateforme=Switch", "fr", "en", "/en/filters/?plateforme=Switch"),
        ("/en/filters/?plateforme=Switch", "en", "fr", "/filtres/?plateforme=Switch"),
    ],
)
def test_htmx_results_resend_the_switcher_out_of_band(
    client: Client, path: str, current: str, other: str, other_href: str
) -> None:
    """A live filter returns the results fragment and the switcher out-of-band, on the new URL."""
    _seed()

    response = client.get(path, headers=HTMX)

    html = response.content.decode()
    assert "<html" not in html
    assert "Charlie" in html
    assert "Alpha" not in html
    navs = _switcher_navs(html)
    assert len(navs) == 1
    assert 'hx-swap-oob="true"' in navs[0]
    hrefs = _switcher_hrefs(html)
    assert hrefs[current] == path
    assert hrefs[other] == other_href


@pytest.mark.django_db
@pytest.mark.parametrize("headers", [{}, HTMX])
def test_invalid_filters_return_200_with_an_error(client: Client, headers: dict[str, str]) -> None:
    """Invalid filters give a 200 with the French error and no card, never a 500."""
    _seed()

    response = client.get(URL, {"note_min": "9", "note_max": "1"}, headers=headers)

    html = response.content.decode()
    assert response.status_code == 200
    assert "La note minimale ne peut pas dépasser la note maximale." in html
    assert "Charlie" not in html
    assert client.get(URL, {"note_min": "11"}, headers=headers).status_code == 200


@pytest.mark.django_db
def test_switcher_escapes_a_hostile_query_string(client: Client) -> None:
    """A script in the query string never comes back raw, in the page or the HTMX fragment."""
    for headers in ({}, HTMX):
        response = client.get(URL, {"tri": '"><script>alert(1)</script>'}, headers=headers)
        html = response.content.decode()
        assert "<script>alert(1)</script>" not in html
        assert _switcher_hrefs(html)["en"].startswith("/en/filters/?tri=")


@pytest.mark.django_db
def test_filter_views_refuse_post(client: Client) -> None:
    """The results and the form fragment only accept GET."""
    assert client.post(URL).status_code == 405
    assert client.post("/filtres/formulaire/").status_code == 405
