import ast
import importlib
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest
from django.apps import apps as django_apps
from django.contrib.auth.models import User
from django.http import HttpRequest
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import translation
from django.utils.translation.template import templatize
from pytest_django import Settings

from config.context_processors import LanguageLink, language_links
from config.i18n import fallback_lang, is_english, localized
from modules.games import services as games_services
from modules.games.services import GameMetadata, MediaFile
from modules.reviews import services as reviews_services
from modules.reviews.models import Criterion
from modules.tags import services as tags_services
from tests.admin_login import login_verified

ROOT = Path(__file__).resolve().parent.parent
PO_PATH = ROOT / "locale" / "en" / "LC_MESSAGES" / "django.po"
# Admin pages stay French: their templates are not translated.
UNTRANSLATED_TEMPLATE_DIRS = frozenset({"admin", "catalog"})

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32
PDF = b"%PDF-1.4\n%%EOF\n"
MEDIA_SPEC = [
    ("box_2d", PNG, "png"),
    ("box_3d", PNG, "png"),
    ("wheel", PNG, "png"),
    ("fanart", PNG, "jpg"),
    ("screenshot", PNG, "png"),
    ("title_screen", PNG, "png"),
    ("support", PNG, "png"),
    ("video", MP4, "mp4"),
    ("manual", PDF, "pdf"),
]
TITLE = "Sonic the Hedgehog"
SYNOPSIS_FR = "Le Dr Robotnik a volé les Émeraudes du Chaos."
SYNOPSIS_EN = "Dr. Robotnik has stolen the Chaos Emeralds."
# Weighted mean (9 + 7 + 7 + 7 * 3 + 7 * 2) / 8 = 7.25, rounded half up to 7.3.
SCORES: dict[str, int | None] = {
    "graphismes": 9,
    "animation": 7,
    "bande-son": 7,
    "jouabilite": 7,
    "duree-de-vie": None,
    "tenue-dans-le-temps": 7,
}
PUBLISHED_ON = date(2026, 12, 19)
SEEDED_ENGLISH = {
    "graphismes": "Graphics",
    "animation": "Animation",
    "bande-son": "Soundtrack",
    "jouabilite": "Playability",
    "duree-de-vie": "Longevity",
    "tenue-dans-le-temps": "Timelessness",
}
FRENCH_CRITERIA = ("Graphismes", "Bande-son", "Jouabilité", "Durée de vie", "Tenue dans le temps")
# French texts of the layout that must never reach an English page.
FRENCH_LAYOUT = (
    "Aller au contenu",
    'aria-label="Navigation principale"',
    'aria-label="Langue"',
    "Moins de volts",
)
HTMX = {"HX-Request": "true"}
ENGLISH_BROWSER = {"Accept-Language": "en"}
SOURCE_DIR: dict[str, Path] = {}


@pytest.fixture(autouse=True)
def reset_language() -> Iterator[None]:
    """Drop the language a /en/ request activated, so later tests start in French."""
    yield
    translation.deactivate()


@pytest.fixture(autouse=True)
def media_root(settings: Settings, tmp_path: Path) -> None:
    """Point MEDIA_ROOT and the source directory of MediaFile paths at temporary directories."""
    settings.MEDIA_ROOT = tmp_path / "media"
    SOURCE_DIR["path"] = tmp_path / "source"
    SOURCE_DIR["path"].mkdir()


def _media(kind: str, content: bytes, extension: str) -> MediaFile:
    """Build a MediaFile backed by a new temporary file."""
    path = SOURCE_DIR["path"] / f"{uuid4().hex}.src"
    path.write_bytes(content)
    return MediaFile(kind=kind, path=path, extension=extension)


def _game(*, synopsis_en: str = SYNOPSIS_EN, with_media: bool = True, review: bool = True) -> int:
    """Create Sonic with metadata, a Plateforme/Platform genre and a review; return its id."""
    saved = games_services.save_game_metadata(
        metadata=GameMetadata(
            screenscraper_id=3,
            screenscraper_system_id=1,
            title=TITLE,
            platform="Megadrive",
            release_date=date(1991, 6, 23),
            publisher="Sega",
            developer="Sonic Team",
            players="1-2",
            synopsis=SYNOPSIS_FR,
            community_rating=7.5,
            synopsis_en=synopsis_en,
        ),
        media=[_media(*spec) for spec in MEDIA_SPEC] if with_media else [],
    )
    tags_services.set_game_genres(
        game_id=saved.game_id, names=["Plateforme"], english_names={"Plateforme": "Platform"}
    )
    if review:
        reviews_services.create_review(
            game_id=saved.game_id, scores=SCORES, published_on=PUBLISHED_ON
        )
    return saved.game_id


def _html(client: Client, path: str, headers: dict[str, str] | None = None) -> str:
    """GET a page, check it answers 200 and return its decoded body."""
    response = client.get(path, headers=headers)
    assert response.status_code == 200, (path, response.status_code)
    return response.content.decode()


def _attr(tag: str, name: str) -> str:
    """Return the value of an attribute in an opening tag."""
    match = re.search(rf'\b{name}="([^"]*)"', tag)
    assert match is not None, (name, tag)
    return match.group(1)


def _switcher_navs(html: str) -> list[str]:
    """Return the opening tags of every language switcher <nav> in the markup."""
    return re.findall(r'<nav\b[^>]*\bid="lang-switch"[^>]*>', html)


def _switcher(html: str) -> dict[str, str]:
    """Map each language code of the language switcher to the opening tag of its link."""
    match = re.search(r'<nav\b[^>]*\bid="lang-switch"[^>]*>(.*?)</nav>', html, re.S)
    assert match is not None
    return {_attr(tag, "hreflang"): tag for tag in re.findall(r"<a\b[^>]*>", match.group(1))}


def _synopsis_tag(html: str) -> str:
    """Return the opening tag of the synopsis paragraph of the game page."""
    match = re.search(r'id="synopsis-titre"[^>]*>[^<]*</h3>\s*(<p\b[^>]*>)', html)
    assert match is not None
    return match.group(1)


def _alternates(html: str) -> dict[str, str]:
    """Map each hreflang of the <link rel="alternate"> tags to its href."""
    tags = re.findall(r'<link rel="alternate"[^>]*>', html)
    return {_attr(tag, "hreflang"): _attr(tag, "href") for tag in tags}


def _tab(html: str, label: str) -> str:
    """Return the opening tag of the main navigation tab showing the given label."""
    match = re.search(rf'(<a\b[^>]*class="tab"[^>]*>){re.escape(label)}</a>', html)
    assert match is not None, label
    return match.group(1)


def _assert_absent(html: str, texts: tuple[str, ...]) -> None:
    """Fail if any of the texts appears in the page."""
    leftovers = [text for text in texts if text in html]
    assert leftovers == []


# config.i18n


@pytest.mark.parametrize(
    ("language", "text_en", "expected"),
    [
        ("fr", "Hello", "Bonjour"),
        ("en", "Hello", "Hello"),
        ("en", "", "Bonjour"),
        ("fr", "", "Bonjour"),
    ],
)
def test_localized_picks_english_only_when_active_and_filled(
    language: str, text_en: str, expected: str
) -> None:
    """localized returns the English text only under English and when it is not empty."""
    with translation.override(language):
        assert localized("Bonjour", text_en) == expected


def test_is_english_follows_the_active_language() -> None:
    """is_english is True under English only, and False with no active language."""
    with translation.override("en"):
        assert is_english()
    with translation.override("fr"):
        assert not is_english()
    with translation.override(None):
        assert not is_english()
        assert localized("Bonjour", "Hello") == "Bonjour"


@pytest.mark.parametrize(
    ("language", "text", "text_en", "expected"),
    [
        ("en", "Bonjour", "", "fr"),
        ("en", "Bonjour", "Hello", ""),
        ("en", "", "", ""),
        ("en", "", "Hello", ""),
        ("fr", "Bonjour", "", ""),
        ("fr", "Bonjour", "Hello", ""),
        (None, "Bonjour", "", ""),
    ],
)
def test_fallback_lang_marks_only_a_french_fallback_under_english(
    language: str | None, text: str, text_en: str, expected: str
) -> None:
    """fallback_lang is "fr" only when English is active and localized falls back to French."""
    with translation.override(language):
        assert fallback_lang(text, text_en) == expected


# URLs


@pytest.mark.parametrize(
    ("name", "args", "french", "english"),
    [
        ("reviews:home", [], "/", "/en/"),
        ("reviews:game", [7], "/jeux/7/", "/en/games/7/"),
        ("filters:results", [], "/filtres/", "/en/filters/"),
        ("filters:form", [], "/filtres/formulaire/", "/en/filters/form/"),
        ("tags:list", [], "/genres/", "/en/genres/"),
        ("tags:detail", ["action"], "/genres/action/", "/en/genres/action/"),
        ("stats:index", [], "/stats/", "/en/stats/"),
        ("stats:summary", [], "/stats/resume/", "/en/stats/summary/"),
        ("stats:platforms", [], "/stats/plateformes/", "/en/stats/platforms/"),
        ("admin:index", [], "/admin/", "/admin/"),
    ],
)
def test_urls_reverse_per_language(
    name: str, args: list[object], french: str, english: str
) -> None:
    """Public URLs are French without a prefix and translated under /en/; the admin is not."""
    with translation.override("fr"):
        assert reverse(name, args=args) == french
    with translation.override("en"):
        assert reverse(name, args=args) == english


@pytest.mark.django_db
@pytest.mark.parametrize("path", ["/en/jeux/{id}/", "/games/{id}/", "/en/filtres/", "/en/admin/"])
def test_mixed_language_urls_are_not_found(client: Client, path: str) -> None:
    """A French path under /en/, an English path without it, or a prefixed admin is a 404."""
    game_id = _game(with_media=False)

    assert client.get(path.format(id=game_id)).status_code == 404


@pytest.mark.django_db
def test_admin_stays_french_whatever_the_browser_language(client: Client) -> None:
    """The admin, outside i18n_patterns, stays French even for an English browser."""
    html = _html(client, "/admin/login/", headers=ENGLISH_BROWSER)

    assert 'lang="fr"' in html


@pytest.mark.parametrize("language", ["fr", "en"])
def test_language_links_keep_the_admin_url(language: str) -> None:
    """On an admin page, both language links point to the same unprefixed URL."""
    request = RequestFactory().get("/admin/reviews/review/?q=sonic")

    with translation.override(language):
        links = language_links(request)["language_links"]

    assert links == [
        LanguageLink(
            code="fr",
            name="Français",
            url="/admin/reviews/review/?q=sonic",
            absolute_url="http://testserver/admin/reviews/review/?q=sonic",
            current=language == "fr",
        ),
        LanguageLink(
            code="en",
            name="English",
            url="/admin/reviews/review/?q=sonic",
            absolute_url="http://testserver/admin/reviews/review/?q=sonic",
            current=language == "en",
        ),
    ]


@pytest.mark.parametrize(
    ("path", "fr_url", "en_url"),
    [
        ("/jeux/7/?x=1", "/jeux/7/?x=1", "/en/games/7/?x=1"),
        ("/en/stats/platforms/", "/stats/plateformes/", "/en/stats/platforms/"),
        ("/en/stats/", "/stats/", "/en/stats/"),
        ("/stats/resume/", "/stats/resume/", "/en/stats/summary/"),
    ],
)
def test_language_links_absolute_url_uses_the_request_host(
    settings: Settings, path: str, fr_url: str, en_url: str
) -> None:
    """absolute_url is the translated URL on the request's scheme and host."""
    settings.ALLOWED_HOSTS = ["example.com"]
    request = RequestFactory().get(path, secure=True, headers={"Host": "example.com"})

    with translation.override("en" if path.startswith("/en/") else "fr"):
        links = {link.code: link for link in language_links(request)["language_links"]}

    assert (links["fr"].url, links["en"].url) == (fr_url, en_url)
    assert links["fr"].absolute_url == f"https://example.com{fr_url}"
    assert links["en"].absolute_url == f"https://example.com{en_url}"


def _hostile_request(path: str) -> HttpRequest:
    """Return a request whose path is set raw, past RequestFactory's normalization."""
    request = RequestFactory().get("/x", HTTP_HOST="testserver")
    request.path = request.path_info = path
    return request


@pytest.mark.parametrize("language", ["fr", "en"])
def test_language_links_never_keep_a_netloc_path_host(language: str) -> None:
    """A path like //evil.com/x falls back to the home page, never to another host."""
    request = _hostile_request("//evil.com/x")
    assert request.get_full_path() == "//evil.com/x"

    with translation.override(language):
        links = language_links(request)["language_links"]

    assert [(link.code, link.url, link.absolute_url) for link in links] == [
        ("fr", "/", "http://testserver/"),
        ("en", "/en/", "http://testserver/en/"),
    ]


@pytest.mark.parametrize("path", ["///evil.com/x", "////evil.com/x", "/\\evil.com/x"])
@pytest.mark.parametrize("language", ["fr", "en"])
def test_language_links_never_point_to_a_browser_parsed_host(path: str, language: str) -> None:
    """Paths a browser reads as another host (///host, /\\host) never reach the links."""
    request = _hostile_request(path)

    with translation.override(language):
        links = language_links(request)["language_links"]

    for link in links:
        # Browsers resolve an href starting with // (any number of slashes) or with a
        # backslash as a scheme-relative URL on another host.
        assert link.url.startswith("/"), link
        assert not link.url.startswith("//"), link
        assert "\\" not in link.url, link
        assert link.absolute_url.startswith("http://testserver/"), link


# Full pages: French unchanged, English translated


@pytest.mark.django_db
def test_french_game_page_is_unchanged_for_an_english_browser(client: Client) -> None:
    """The unprefixed game page stays French (lang, labels, dates, decimal comma)."""
    game_id = _game()

    html = _html(client, f"/jeux/{game_id}/", headers=ENGLISH_BROWSER)

    assert '<html lang="fr">' in html
    for text in (
        "Notre review",
        "Non applicable",
        "19 décembre 2026",
        "23 juin 1991",
        'aria-label="Note : 7,3 sur 10"',
        "7,3</div>",
        "7,5/10",
        "Jouabilité",
        ", coefficient 3",
        SYNOPSIS_FR,
        ">Plateforme</a>",
        f'alt="Capture d&#x27;écran de {TITLE}"',
        'data-label-unmute="Activer le son"',
        'data-label-play="Lecture"',
        'aria-label="Langue"',
        "Aller au contenu",
    ):
        assert text in html, text
    _assert_absent(html, (SYNOPSIS_EN, "Playability", "Our review", ">Platform</a>"))


@pytest.mark.django_db
def test_english_game_page_is_translated(client: Client) -> None:
    """Under /en/ the game page is English: labels, criteria, dates, numbers, alts, video."""
    game_id = _game()

    html = _html(client, f"/en/games/{game_id}/")

    assert '<html lang="en">' in html
    for text in (
        "Our review",
        "Not applicable",
        '<span class="sr-only"> out of 10</span>',
        "Dec. 19, 2026",
        "June 23, 1991",
        'aria-label="Score: 7.3 out of 10"',
        "7.3</div>",
        "7.5/10",
        ", weight 3",
        SYNOPSIS_EN,
        *SEEDED_ENGLISH.values(),
        ">Platform</a>",
        'href="/en/genres/plateforme/"',
        ">Release date<",
        ">Developer<",
        ">Publisher<",
        ">Players<",
        ">Community rating<",
        f'alt="Screenshot of {TITLE}"',
        f'alt="{TITLE} title screen"',
        f'alt="{TITLE} game media"',
        f'alt="Box art of {TITLE}"',
        f'alt="{TITLE} logo"',
        f'aria-label="{TITLE} video"',
        "Your browser cannot play this video.",
        'aria-label="Video controls"',
        'data-label-unmute="Sound on"',
        'data-label-mute="Sound off"',
        'data-label-play="Play"',
        'data-label-pause="Pause"',
        "Manual (PDF)",
        "Skip to content",
        'aria-label="Main navigation"',
        'aria-label="Language"',
        "Fewer volts, more verdicts.",
    ):
        assert text in html, text
    _assert_absent(
        html,
        (
            *FRENCH_LAYOUT,
            *FRENCH_CRITERIA,
            SYNOPSIS_FR,
            "Notre review",
            "Non applicable",
            "sur 10",
            "Note :",
            "coefficient",
            "Plateforme",
            "Date de sortie",
            "Développeur",
            "Éditeur",
            "Joueurs",
            "Note de la communauté",
            "décembre",
            "juin",
            "Capture d",
            "Écran titre",
            "Support de",
            "Jaquette de",
            "Logo de",
            "Vidéo de",
            "Votre navigateur",
            "Commandes de la vidéo",
            "Activer le son",
            "Couper le son",
            "Lecture",
            "Manuel",
            "7,3",
            "7,5",
        ),
    )


@pytest.mark.django_db
def test_english_home_page_is_translated(client: Client) -> None:
    """Under /en/ the home page is English, with its HTMX and links under /en/."""
    game_id = _game(with_media=False)
    other = games_services.create_game(title="Neon Drift", platform="PC").pk
    reviews_services.create_review(
        game_id=other, scores={"jouabilite": 6}, published_on=date(2026, 1, 5)
    )

    html = _html(client, "/en/")

    assert '<html lang="en">' in html
    for text in (
        "Games tested under full load, scored out of 10.",
        "Powering up…",
        'hx-get="/en/stats/summary/"',
        'hx-get="/en/filters/form/"',
        "Sort and filter",
        'href="/en/filters/"',
        "See all reviews",
        "On the test bench",
        "Top criteria",
        "Graphics",
        "Soundtrack",
        'aria-label="Score: 7.3 out of 10"',
        "Dec. 19, 2026",
        "Already tested",
        "Jan. 5, 2026",
        f'href="/en/games/{game_id}/"',
        f'href="/en/games/{other}/"',
        'href="/en/genres/plateforme/"',
    ):
        assert text in html, text
    _assert_absent(
        html,
        (
            *FRENCH_LAYOUT,
            *FRENCH_CRITERIA,
            "Des jeux testés",
            "Mise sous tension",
            'hx-get="/stats/"',
            'hx-get="/stats/resume/"',
            'hx-get="/en/stats/"',
            'hx-get="/filtres/formulaire/"',
            "Trier et filtrer",
            "Voir toutes les reviews",
            "Sur le banc",
            "Meilleurs critères",
            "Déjà testés",
            "Note :",
            "décembre",
            "janvier",
            f'href="/jeux/{game_id}/"',
        ),
    )


@pytest.mark.django_db
def test_english_home_page_empty_state(client: Client) -> None:
    """With no review, the English home page shows the English empty state."""
    html = _html(client, "/en/")

    assert "No game on the bench yet." in html
    assert "Write a review" in html
    _assert_absent(html, ("Aucun jeu sur le banc", "Écrire une review"))


@pytest.mark.django_db
def test_english_genre_pages_are_translated(client: Client) -> None:
    """The English genre list and detail use the English tag name and English texts."""
    _game(with_media=False)
    second = games_services.create_game(title="Neon Drift", platform="PC").pk
    tags_services.set_game_genres(game_id=second, names=["Plateforme"])

    listing = _html(client, "/en/genres/")
    detail = _html(client, "/en/genres/plateforme/")

    assert ">Platform</span>" in listing
    assert "2 games" in listing
    assert 'href="/en/genres/plateforme/"' in listing
    assert "<title>Genres · Undervolt Review</title>" in listing
    assert "<title>Platform · Undervolt Review</title>" in detail
    assert ">Platform</h1>" in detail
    assert "All genres" in detail
    assert 'href="/en/genres/"' in detail
    _assert_absent(listing + detail, (*FRENCH_LAYOUT, "Plateforme", "jeux", "Tous les genres"))


@pytest.mark.django_db
def test_english_genre_pages_show_average_and_untested_games(client: Client) -> None:
    """The English genre pages show the average, the tested cards and the untested games."""
    game_id = _game()
    untested = games_services.create_game(title="Neon Drift", platform="PC").pk
    tags_services.set_game_genres(game_id=untested, names=["Plateforme"])
    tags_services.create_tag(name="Course", slug="course")
    course_game = games_services.create_game(title="Rally", platform="PC").pk
    tags_services.add_game_to_tag(slug="course", game_id=course_game)

    listing = _html(client, "/en/genres/")
    detail = _html(client, "/en/genres/plateforme/")

    assert "Average score 7.3 out of 10" in listing
    assert "Not tested yet<" in listing
    for text in (
        "Tested games",
        "Not tested yet",
        f'href="/en/games/{game_id}/"',
        f'href="/en/games/{untested}/"',
        f'alt="Box art of {TITLE}"',
        'aria-label="Score: 7.3 out of 10"',
    ):
        assert text in detail, text
    assert detail.index("Tested games") < detail.index("Not tested yet")
    _assert_absent(
        listing + detail,
        (
            "Note moyenne",
            "sur 10",
            "Pas encore testé",
            "Jeux testés",
            "Jaquette de",
            "7,3",
            'href="/jeux/',
        ),
    )


@pytest.mark.django_db
def test_english_genre_count_singular(client: Client) -> None:
    """A genre holding one game reads '1 game' in English and '1 jeu' in French."""
    _game(with_media=False)

    assert "1 game<" in _html(client, "/en/genres/")
    assert "1 jeu<" in _html(client, "/genres/")


@pytest.mark.django_db
def test_english_genre_detail_empty_state(client: Client) -> None:
    """A genre without games says so in English, with the French name as fallback title."""
    tags_services.create_tag(name="Course", slug="course")

    html = _html(client, "/en/genres/course/")

    assert "No game in this genre yet." in html
    assert ">Course</h1>" in html
    assert "Aucun jeu dans ce genre" not in html


@pytest.mark.django_db
def test_english_genre_list_without_any_genre(client: Client) -> None:
    """With no genre at all, the English list says so in English."""
    html = _html(client, "/en/genres/")

    assert "No genre yet." in html
    assert "Aucun genre" not in html


@pytest.mark.django_db
def test_english_stats_page_is_translated(client: Client) -> None:
    """The English stats page translates every block: figures, extremes, criteria, platforms."""
    game_id = _game()
    other = games_services.create_game(title="Neon Drift", platform="PC").pk
    reviews_services.create_review(
        game_id=other, scores={"jouabilite": 6}, published_on=date(2026, 1, 5)
    )

    html = _html(client, "/en/stats/")

    assert '<html lang="en">' in html
    for text in (
        "<title>Stats · Undervolt Review</title>",
        "Test bench readings",
        "Key figures",
        "Highest score",
        "Lowest score",
        f'href="/en/games/{game_id}/"',
        f'href="/en/games/{other}/"',
        f'alt="Box art of {TITLE}"',
        'aria-label="Score: 7.3 out of 10"',
        'aria-label="Score: 6 out of 10"',
        "Average by criterion",
        *SEEDED_ENGLISH.values(),
        ", weight 3",
        ", weight 2",
        "9.0",
        "Never scored",
        "Score distribution",
        "1 review scored 7",
        "1 review scored 6",
        "0 reviews scored 0",
        "Average score by platform",
        ">Platform</th>",
        ">Average score</th>",
        "7.3",
        '<span class="sr-only"> out of 10</span>',
    ):
        assert text in html, text
    assert html.index(f'href="/en/games/{game_id}/"') < html.index(f'href="/en/games/{other}/"')
    assert re.findall(r'<th scope="row">([^<]*)</th>', html) == ["Megadrive", "PC"]
    _assert_absent(
        html,
        (
            *FRENCH_LAYOUT,
            *FRENCH_CRITERIA,
            "Banc de mesure",
            "Chiffres clés",
            "Meilleure note",
            "Note la plus basse",
            "Moyenne par critère",
            "Jamais noté",
            "Répartition",
            "notée",
            "Note moyenne",
            "Note :",
            "sur 10",
            "Jaquette de",
            "coefficient",
            "7,3",
            "9,0",
            'href="/jeux/',
        ),
    )


@pytest.mark.django_db
def test_french_stats_page_for_an_english_browser(client: Client) -> None:
    """The unprefixed stats page stays French, decimal comma included."""
    _game(with_media=False)

    html = _html(client, "/stats/", headers=ENGLISH_BROWSER)

    assert '<html lang="fr">' in html
    for text in (
        "Banc de mesure",
        "Meilleure note",
        "Moyenne par critère",
        "Jamais noté",
        "1 review notée 7",
        'aria-label="Note : 7,3 sur 10"',
        "9,0",
        ", coefficient 3",
    ):
        assert text in html, text
    _assert_absent(html, ("Test bench", "Never scored", "Highest score", "out of 10", "7.3<"))


@pytest.mark.django_db
def test_stats_distribution_plural_in_both_languages(client: Client) -> None:
    """Two reviews in a bucket use the plural sentence, in French and in English."""
    game_id = _game(with_media=False)
    reviews_services.create_review(game_id=game_id, scores={"jouabilite": 7})
    reviews_services.create_review(game_id=game_id, scores={"jouabilite": 4})

    english = _html(client, "/en/stats/")
    french = _html(client, "/stats/")

    assert "2 reviews scored 7" in english
    assert "1 review scored 4" in english
    assert "2 reviews notées 7" in french
    assert "1 review notée 4" in french


@pytest.mark.django_db
def test_english_stats_empty_state(client: Client) -> None:
    """With no review, the English stats page shows the English empty state."""
    html = _html(client, "/en/stats/")

    assert "No review to measure yet." in html
    assert "Test bench readings" in html
    _assert_absent(html, ("Pas encore de review", "Highest score", "Score distribution"))


@pytest.mark.django_db
def test_english_game_page_without_review(client: Client) -> None:
    """An English game page without a review says so in English."""
    game_id = _game(with_media=False, review=False)

    html = _html(client, f"/en/games/{game_id}/")

    assert "No review for this game yet." in html
    assert "Pas encore de review" not in html


# Language switcher and hreflang links


@pytest.mark.django_db
def test_switcher_and_alternates_on_the_french_game_page(client: Client) -> None:
    """On the French game page, the switcher and hreflang links target both versions."""
    game_id = _game(with_media=False)

    html = _html(client, f"/jeux/{game_id}/")

    links = _switcher(html)
    assert list(links) == ["fr", "en"]
    assert _attr(links["fr"], "href") == f"/jeux/{game_id}/"
    assert _attr(links["en"], "href") == f"/en/games/{game_id}/"
    assert _attr(links["en"], "lang") == "en"
    assert _attr(links["fr"], "lang") == "fr"
    assert 'aria-current="true"' in links["fr"]
    assert "aria-current" not in links["en"]
    assert _alternates(html) == {
        "fr": f"http://testserver/jeux/{game_id}/",
        "en": f"http://testserver/en/games/{game_id}/",
        "x-default": f"http://testserver/jeux/{game_id}/",
    }


@pytest.mark.django_db
def test_switcher_on_the_english_page_marks_english_current(client: Client) -> None:
    """On an English page the English link is the current one and French points back."""
    html = _html(client, "/en/stats/")

    links = _switcher(html)
    assert _attr(links["fr"], "href") == "/stats/"
    assert _attr(links["en"], "href") == "/en/stats/"
    assert 'aria-current="true"' in links["en"]
    assert "aria-current" not in links["fr"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("path", "other_href"),
    [
        ("/filtres/?plateforme=PC&tri=score_desc", "/en/filters/?plateforme=PC&amp;tri=score_desc"),
        ("/en/filters/?note_min=3&note_max=8", "/filtres/?note_min=3&amp;note_max=8"),
    ],
)
def test_switcher_keeps_the_query_string(client: Client, path: str, other_href: str) -> None:
    """Switching language on the filters page keeps the filters (the query string)."""
    html = _html(client, path)

    other = "en" if path.startswith("/filtres/") else "fr"
    assert _attr(_switcher(html)[other], "href") == other_href
    assert _alternates(html)[other] == f"http://testserver{other_href}"


@pytest.mark.django_db
def test_switcher_escapes_a_hostile_query_string(client: Client) -> None:
    """A script in the query string never comes back raw in the language links."""
    xss = '"><script>alert(1)</script>'

    html = _html(client, f"/filtres/?tri={xss}")

    assert "<script>alert(1)</script>" not in html
    assert _attr(_switcher(html)["en"], "href").startswith("/en/filters/?tri=")


@pytest.mark.django_db
def test_hreflang_alternates_are_absolute_urls(client: Client) -> None:
    """hreflang alternates are fully-qualified URLs, as search engines require."""
    html = _html(client, "/genres/")

    tags = re.findall(r'<link rel="alternate"[^>]*>', html)
    assert [(_attr(tag, "hreflang"), _attr(tag, "href")) for tag in tags] == [
        ("fr", "http://testserver/genres/"),
        ("en", "http://testserver/en/genres/"),
        ("x-default", "http://testserver/genres/"),
    ]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("path", "french"),
    [
        ("/en/genres/", "http://testserver/genres/"),
        ("/en/stats/", "http://testserver/stats/"),
        (
            "/en/filters/?note_min=3&note_max=8",
            "http://testserver/filtres/?note_min=3&amp;note_max=8",
        ),
    ],
)
def test_x_default_points_to_the_french_page_from_english(
    client: Client, path: str, french: str
) -> None:
    """On an English page, x-default is the absolute French URL, query string included."""
    html = _html(client, path)

    alternates = _alternates(html)
    assert alternates["x-default"] == french
    assert alternates["x-default"] == alternates["fr"]


@pytest.mark.django_db
def test_full_filters_page_has_a_single_switcher_without_oob(client: Client) -> None:
    """Without htmx the filters page carries one switcher, in the header, never out-of-band."""
    html = _html(client, "/filtres/?plateforme=PC")

    navs = _switcher_navs(html)
    assert len(navs) == 1
    assert "hx-swap-oob" not in navs[0]
    assert "hx-swap-oob" not in html


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("path", "current", "other", "other_href", "label"),
    [
        (
            "/filtres/?plateforme=PC&tri=score_desc",
            "fr",
            "en",
            "/en/filters/?plateforme=PC&amp;tri=score_desc",
            "Langue",
        ),
        (
            "/en/filters/?note_min=3&note_max=8",
            "en",
            "fr",
            "/filtres/?note_min=3&amp;note_max=8",
            "Language",
        ),
        (
            "/filtres/?note_min=8&note_max=3",
            "fr",
            "en",
            "/en/filters/?note_min=8&amp;note_max=3",
            "Langue",
        ),
    ],
)
def test_htmx_results_resend_the_switcher_out_of_band(
    client: Client, path: str, current: str, other: str, other_href: str, label: str
) -> None:
    """A live filter re-sends the switcher out-of-band, following the filtered URL."""
    _game(with_media=False)

    html = _html(client, path, headers=HTMX)

    navs = _switcher_navs(html)
    assert len(navs) == 1
    assert 'hx-swap-oob="true"' in navs[0]
    assert _attr(navs[0], "aria-label") == label
    links = _switcher(html)
    assert _attr(links[current], "href") == path.replace("&", "&amp;")
    assert _attr(links[other], "href") == other_href
    assert 'aria-current="true"' in links[current]
    assert "aria-current" not in links[other]
    assert "<html" not in html


@pytest.mark.django_db
def test_htmx_results_switcher_escapes_a_hostile_query_string(client: Client) -> None:
    """The out-of-band switcher never echoes a script from the query string."""
    html = _html(client, '/filtres/?tri="><script>alert(1)</script>', headers=HTMX)

    assert "<script>alert(1)</script>" not in html
    assert _attr(_switcher(html)["en"], "href").startswith("/en/filters/?tri=")


@pytest.mark.django_db
@pytest.mark.parametrize(
    "path", ["/filtres/formulaire/", "/en/filters/form/", "/stats/resume/", "/en/stats/summary/"]
)
def test_other_htmx_fragments_leave_the_switcher_alone(client: Client, path: str) -> None:
    """The home page fragments never replace the switcher with their own URL."""
    _game(with_media=False)

    html = _html(client, path, headers=HTMX)

    assert _switcher_navs(html) == []
    assert "hx-swap-oob" not in html


# Navigation tabs


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("path", "current"),
    [
        ("/", "Reviews"),
        ("/en/", "Reviews"),
        ("/stats/", "Stats"),
        ("/en/stats/", "Stats"),
        ("/genres/", "Genres"),
        ("/en/genres/", "Genres"),
        ("/genres/course/", "Genres"),
        ("/en/genres/course/", "Genres"),
        ("/filtres/", None),
        ("/en/filters/", None),
    ],
)
def test_nav_tab_current_in_both_languages(client: Client, path: str, current: str | None) -> None:
    """Exactly the tab of the current section carries aria-current, in both languages."""
    tags_services.create_tag(name="Course", slug="course")

    html = _html(client, path)

    for label in ("Reviews", "Stats", "Genres"):
        tag = _tab(html, label)
        assert ('aria-current="page"' in tag) is (label == current), (label, tag)


@pytest.mark.django_db
def test_nav_tabs_link_to_the_english_sections(client: Client) -> None:
    """On an English page the navigation tabs link to the English sections."""
    html = _html(client, "/en/genres/")

    assert _attr(_tab(html, "Reviews"), "href") == "/en/"
    assert _attr(_tab(html, "Stats"), "href") == "/en/stats/"
    assert _attr(_tab(html, "Genres"), "href") == "/en/genres/"


# HTMX fragments


@pytest.mark.django_db
def test_stats_fragment_in_both_languages(client: Client) -> None:
    """The HTMX stats fragment is English under /en/ and French without a prefix."""
    _game(with_media=False)

    english = _html(client, "/en/stats/summary/", headers=HTMX)
    french = _html(client, "/stats/resume/", headers=HTMX)

    assert "<span>1 review</span>" in english
    assert "<span>Average score 7.3 out of 10</span>" in english
    assert "<span>1 review</span>" in french
    assert "<span>Note moyenne 7,3 sur 10</span>" in french


@pytest.mark.django_db
def test_stats_fragment_plural_in_english(client: Client) -> None:
    """Two reviews read '2 reviews' in the English fragment."""
    game_id = _game(with_media=False)
    reviews_services.create_review(game_id=game_id, scores={"jouabilite": 6})

    html = _html(client, "/en/stats/summary/", headers=HTMX)

    assert "<span>2 reviews</span>" in html


@pytest.mark.django_db
def test_filter_form_fragment_in_english(client: Client) -> None:
    """The HTMX filter form is English and submits to the English results URL."""
    _game(with_media=False)

    html = _html(client, "/en/filters/form/", headers=HTMX)

    for text in (
        'action="/en/filters/"',
        ">Platform</label>",
        ">Minimum score</label>",
        ">Maximum score</label>",
        ">Sort by</label>",
        '<option value="" selected>All</option>',
        ">Most recent</option>",
        ">Highest scores</option>",
        ">Lowest scores</option>",
        ">Filter</button>",
    ):
        assert text in html, text
    _assert_absent(
        html, ("Plateforme", "Note minimale", "Trier par", "Toutes", "Plus récentes", "Filtrer")
    )


@pytest.mark.django_db
def test_filter_form_fragment_in_french(client: Client) -> None:
    """The unprefixed HTMX filter form keeps its French labels and URL."""
    html = _html(client, "/filtres/formulaire/", headers={**HTMX, **ENGLISH_BROWSER})

    for text in (
        'action="/filtres/"',
        ">Plateforme</label>",
        ">Toutes</option>",
        ">Filtrer</button>",
    ):
        assert text in html, text


@pytest.mark.django_db
def test_filter_results_fragment_in_english(client: Client) -> None:
    """The HTMX results under /en/ are English cards linking to English pages."""
    game_id = _game(with_media=False)

    html = _html(client, "/en/filters/?tri=score_desc", headers=HTMX)

    assert "<html" not in html
    assert 'aria-label="Score: 7.3 out of 10"' in html
    assert "Dec. 19, 2026" in html
    assert f'href="/en/games/{game_id}/"' in html
    assert ">Platform</a>" in html
    _assert_absent(html, ("Note :", "décembre", "Plateforme"))


@pytest.mark.django_db
def test_filter_results_fragment_empty_in_english(client: Client) -> None:
    """No matching review gives the English empty message."""
    html = _html(client, "/en/filters/?note_min=10", headers=HTMX)

    assert "No review matches these filters." in html


@pytest.mark.django_db
def test_filter_results_min_above_max_error_in_both_languages(client: Client) -> None:
    """The min > max error is English under /en/ and French without a prefix."""
    english = _html(client, "/en/filters/?note_min=8&note_max=3", headers=HTMX)
    french = _html(client, "/filtres/?note_min=8&note_max=3", headers=HTMX)

    assert "The minimum score cannot exceed the maximum score." in english
    assert "La note minimale ne peut pas dépasser la note maximale." in french


@pytest.mark.django_db
def test_filter_results_field_error_uses_the_english_label(client: Client) -> None:
    """A field error under /en/ is prefixed by the English label, English punctuation."""
    html = _html(client, "/en/filters/?note_min=11", headers=HTMX)

    assert "Minimum score: Ensure this value is less than or equal to 10." in html
    assert "Note minimale" not in html


@pytest.mark.django_db
def test_english_filters_page_is_live_on_english_urls(client: Client) -> None:
    """The full English filters page loads its live form on the English results URL."""
    html = _html(client, "/en/filters/")

    assert '<html lang="en">' in html
    assert "Sort and filter" in html
    assert 'hx-get="/en/filters/"' in html
    assert "Trier et filtrer" not in html


# Localized data with French fallback


@pytest.mark.django_db
def test_criteria_names_fall_back_to_french_when_english_is_empty() -> None:
    """A criterion without an English name keeps its French name on English pages."""
    game_id = _game(with_media=False, review=False)
    review_id = reviews_services.create_review(game_id=game_id, scores=SCORES).pk
    Criterion.objects.filter(slug="graphismes").update(name_en="")

    with translation.override("en"):
        names = {g.slug: g.name for g in reviews_services.review_criteria(review_id=review_id)}
        top = [g.name for g in reviews_services.top_criteria(review_id=review_id)]
    with translation.override("fr"):
        french = [g.name for g in reviews_services.top_criteria(review_id=review_id)]

    assert names == {**SEEDED_ENGLISH, "graphismes": "Graphismes"}
    assert top == ["Graphismes", "Animation", "Soundtrack"]
    assert french == ["Graphismes", "Animation", "Bande-son"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("synopsis_en", "language", "expected", "expected_lang"),
    [
        (SYNOPSIS_EN, "en", SYNOPSIS_EN, ""),
        (SYNOPSIS_EN, "fr", SYNOPSIS_FR, ""),
        ("", "en", SYNOPSIS_FR, "fr"),
        ("", "fr", SYNOPSIS_FR, ""),
    ],
)
def test_game_page_synopsis_falls_back_to_french(
    synopsis_en: str, language: str, expected: str, expected_lang: str
) -> None:
    """GamePage.synopsis falls back to French, and synopsis_lang flags that fallback."""
    game_id = _game(synopsis_en=synopsis_en, with_media=False, review=False)

    with translation.override(language):
        page = reviews_services.game_page(game_id=game_id)

    assert page.synopsis == expected
    assert page.synopsis_lang == expected_lang
    assert page.detail.synopsis_en == synopsis_en


@pytest.mark.django_db
def test_english_game_page_marks_the_french_synopsis_fallback(client: Client) -> None:
    """The English page shows the French synopsis fallback with lang="fr" on its paragraph."""
    game_id = _game(synopsis_en="", with_media=False)

    html = _html(client, f"/en/games/{game_id}/")

    assert '<html lang="en">' in html
    assert _attr(_synopsis_tag(html), "lang") == "fr"
    assert f'lang="fr">{SYNOPSIS_FR}</p>' in html


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("synopsis_en", "path", "text"),
    [
        (SYNOPSIS_EN, "/en/games/{id}/", SYNOPSIS_EN),
        (SYNOPSIS_EN, "/jeux/{id}/", SYNOPSIS_FR),
        ("", "/jeux/{id}/", SYNOPSIS_FR),
    ],
)
def test_synopsis_in_the_page_language_has_no_lang_attribute(
    client: Client, synopsis_en: str, path: str, text: str
) -> None:
    """A synopsis already in the page language carries no lang attribute."""
    game_id = _game(synopsis_en=synopsis_en, with_media=False)

    html = _html(client, path.format(id=game_id))

    assert "lang=" not in _synopsis_tag(html)
    assert f">{text}</p>" in html


@pytest.mark.django_db
def test_english_game_page_without_any_synopsis_has_no_synopsis_block(client: Client) -> None:
    """With neither a French nor an English synopsis, the English page shows no synopsis."""
    saved = games_services.save_game_metadata(
        metadata=GameMetadata(
            screenscraper_id=9,
            screenscraper_system_id=1,
            title="Neon Drift",
            platform="PC",
            release_date=None,
            publisher="",
            developer="",
            players="",
            synopsis="",
            community_rating=None,
        ),
        media=[],
    )

    html = _html(client, f"/en/games/{saved.game_id}/")

    assert 'id="synopsis-titre"' not in html
    assert "max-w-prose text-text-soft" not in html


# save_game_metadata: English synopsis on refresh


def _refresh(*, synopsis: str = SYNOPSIS_FR, synopsis_en: str) -> int:
    """Save Sonic's metadata again, as a ScreenScraper refresh does; return its id."""
    saved = games_services.save_game_metadata(
        metadata=GameMetadata(
            screenscraper_id=3,
            screenscraper_system_id=1,
            title=TITLE,
            platform="Megadrive",
            release_date=date(1991, 6, 23),
            publisher="Sega",
            developer="Sonic Team",
            players="1-2",
            synopsis=synopsis,
            community_rating=7.5,
            synopsis_en=synopsis_en,
        ),
        media=[],
    )
    return saved.game_id


def _type_english_synopsis_in_admin(client: Client, game_id: int, synopsis_en: str) -> None:
    """Log a superuser in and save the game's change form with a new English synopsis."""
    admin = User.objects.create_superuser("admin", "admin@example.com", "pw")
    login_verified(client, admin)
    response = client.post(
        reverse("admin:games_game_change", args=[game_id]),
        {
            "title": TITLE,
            "platform": "Megadrive",
            "release_date": "1991-06-23",
            "publisher": "Sega",
            "developer": "Sonic Team",
            "players": "1-2",
            "synopsis": SYNOPSIS_FR,
            "synopsis_en": synopsis_en,
            "community_rating": "7.5",
            "screenscraper_id": "3",
            "media-TOTAL_FORMS": "0",
            "media-INITIAL_FORMS": "0",
            "media-MIN_NUM_FORMS": "0",
            "media-MAX_NUM_FORMS": "0",
        },
    )
    assert response.status_code == 302, response.content.decode()[:2000]


@pytest.mark.django_db
def test_refresh_without_english_keeps_the_admin_typed_synopsis(client: Client) -> None:
    """A refresh bringing no English synopsis keeps the one typed in the admin."""
    game_id = _game(synopsis_en="", with_media=False, review=False)
    _type_english_synopsis_in_admin(client, game_id, "Typed in the admin.")
    assert games_services.get_game_detail(game_id).synopsis_en == "Typed in the admin."

    assert _refresh(synopsis="Nouveau synopsis.", synopsis_en="") == game_id

    detail = games_services.get_game_detail(game_id)
    assert detail.synopsis == "Nouveau synopsis."
    assert detail.synopsis_en == "Typed in the admin."
    with translation.override("en"):
        assert reviews_services.game_page(game_id=game_id).synopsis == "Typed in the admin."


@pytest.mark.django_db
def test_refresh_with_english_replaces_the_english_synopsis(client: Client) -> None:
    """A refresh bringing an English synopsis replaces the stored one, admin-typed included."""
    game_id = _game(synopsis_en="", with_media=False, review=False)
    _type_english_synopsis_in_admin(client, game_id, "Typed in the admin.")

    _refresh(synopsis_en=SYNOPSIS_EN)

    assert games_services.get_game_detail(game_id).synopsis_en == SYNOPSIS_EN


@pytest.mark.django_db
def test_refresh_without_english_keeps_an_imported_english_synopsis() -> None:
    """An English synopsis from an earlier import survives a refresh without one."""
    game_id = _game(synopsis_en=SYNOPSIS_EN, with_media=False, review=False)

    _refresh(synopsis_en="")

    assert games_services.get_game_detail(game_id).synopsis_en == SYNOPSIS_EN


@pytest.mark.django_db
def test_tags_fall_back_to_french_and_sort_by_localized_name() -> None:
    """Tags without an English name keep the French one; lists sort by the shown name."""
    game_id = games_services.create_game(title="Neon Drift", platform="PC").pk
    tags_services.set_game_genres(
        game_id=game_id,
        names=["Plateforme", "Action", "Course", "Aventure"],
        english_names={"Plateforme": "Platform", "Course": "Racing", "Aventure": "Adventure"},
    )

    with translation.override("en"):
        english = [tag.name for tag in tags_services.list_tags()]
        english_for_game = [tag.name for tag in tags_services.tags_for_games([game_id])[game_id]]
        detail = tags_services.tag_detail(slug="action").name
    with translation.override("fr"):
        french = [tag.name for tag in tags_services.list_tags()]
        french_for_game = [tag.name for tag in tags_services.tags_for_games([game_id])[game_id]]

    assert english == ["Action", "Adventure", "Platform", "Racing"]
    assert english_for_game == english
    assert detail == "Action"
    assert french == ["Action", "Aventure", "Course", "Plateforme"]
    assert french_for_game == french


@pytest.mark.django_db
def test_gallery_alt_texts_follow_the_active_language() -> None:
    """The stills' alt texts are translated when the game page data is built."""
    game_id = _game(review=False)

    with translation.override("en"):
        english = [image.alt for image in reviews_services.game_page(game_id=game_id).extra_images]
    with translation.override("fr"):
        french = [image.alt for image in reviews_services.game_page(game_id=game_id).extra_images]

    assert english == [f"Screenshot of {TITLE}", f"{TITLE} title screen", f"{TITLE} game media"]
    assert french == [
        f"Capture d'écran de {TITLE}",
        f"Écran titre de {TITLE}",
        f"Support de {TITLE}",
    ]


# Migration 0004


@pytest.mark.django_db
def test_migration_seeded_the_english_criterion_names() -> None:
    """After the migrations, the six seeded criteria carry their English names."""
    assert dict(Criterion.objects.values_list("slug", "name_en")) == SEEDED_ENGLISH


@pytest.mark.django_db
def test_migration_english_names_never_overwrite_a_typed_one() -> None:
    """Running the seeding again fills only empty English names."""
    Criterion.objects.filter(slug="graphismes").update(name_en="Visuals")
    Criterion.objects.filter(slug="bande-son").update(name_en="")
    migration = importlib.import_module("modules.reviews.migrations.0004_english_names")

    migration.name_in_english(django_apps, None)

    names = dict(Criterion.objects.values_list("slug", "name_en"))
    assert names == {**SEEDED_ENGLISH, "graphismes": "Visuals"}


# Translation catalog


@dataclass(frozen=True, slots=True)
class PoEntry:
    """One message of the .po file."""

    msgid: str
    msgid_plural: str | None
    msgstrs: tuple[str, ...]
    fuzzy: bool


_PO_KEYWORD = re.compile(r'^(msgid|msgid_plural|msgstr(?:\[\d+\])?)\s+(".*")$')


def _parse_po(text: str) -> list[PoEntry]:
    """Parse the messages of a .po file (header and obsolete entries left out)."""
    entries: list[PoEntry] = []
    for block in re.split(r"\n\s*\n", text):
        fields: dict[str, str] = {}
        key: str | None = None
        fuzzy = False
        for line in block.splitlines():
            line = line.strip()
            if line.startswith("#,") and "fuzzy" in line:
                fuzzy = True
            if not line or line.startswith("#"):
                continue
            match = _PO_KEYWORD.match(line)
            if match:
                key = match.group(1)
                fields[key] = ast.literal_eval(match.group(2))
            else:
                assert key is not None and line.startswith('"'), line
                fields[key] += ast.literal_eval(line)
        if not fields.get("msgid"):
            continue
        plural = fields.get("msgid_plural")
        if plural is None:
            msgstrs: tuple[str, ...] = (fields["msgstr"],)
        else:
            msgstrs = tuple(fields[f"msgstr[{index}]"] for index in range(2))
        entries.append(PoEntry(fields["msgid"], plural, msgstrs, fuzzy))
    return entries


ENTRIES = _parse_po(PO_PATH.read_text(encoding="utf-8"))
_PY_STR = r"""u(?:'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")"""
_TEMPLATE_GETTEXT = re.compile(rf"\bgettext\(({_PY_STR})\)")
_TEMPLATE_NGETTEXT = re.compile(rf"\bngettext\(({_PY_STR}), ({_PY_STR}), count\)")
_TEMPLATE_CONSTANT = re.compile(r"""(?<!\w)_\(("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')\)""")
_GETTEXT_FUNCTIONS = frozenset(
    {"_", "gettext", "gettext_lazy", "gettext_noop", "ngettext", "ngettext_lazy"}
)


def _public_templates() -> list[Path]:
    """Return every public template (the admin and catalog ones stay French)."""
    paths = [*(ROOT / "templates").rglob("*.html"), *ROOT.glob("modules/*/templates/**/*.html")]
    return sorted(
        path
        for path in paths
        if not UNTRANSLATED_TEMPLATE_DIRS & set(path.relative_to(ROOT).parts[:-1])
    )


def _template_msgids() -> set[str]:
    """Return every msgid (singular and plural) marked in the public templates."""
    found: set[str] = set()
    for path in _public_templates():
        source = templatize(path.read_text(encoding="utf-8"), origin=str(path))
        for match in _TEMPLATE_GETTEXT.finditer(source):
            found.add(ast.literal_eval(match.group(1)))
        for match in _TEMPLATE_NGETTEXT.finditer(source):
            found.update(ast.literal_eval(group) for group in match.groups())
        for match in _TEMPLATE_CONSTANT.finditer(source):
            found.add(ast.literal_eval(match.group(1)))
    return found


def _python_msgids() -> set[str]:
    """Return every msgid passed as a literal to a gettext function in modules/ and config/."""
    found: set[str] = set()
    for folder in ("modules", "config"):
        for path in (ROOT / folder).rglob("*.py"):
            if "migrations" in path.parts:
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                name = (
                    func.id
                    if isinstance(func, ast.Name)
                    else func.attr
                    if isinstance(func, ast.Attribute)
                    else ""
                )
                if name in _GETTEXT_FUNCTIONS:
                    found.update(
                        arg.value
                        for arg in node.args[:2]
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                    )
    return found


def _po_msgids() -> set[str]:
    """Return every msgid and msgid_plural of the .po file."""
    return {entry.msgid for entry in ENTRIES} | {
        entry.msgid_plural for entry in ENTRIES if entry.msgid_plural is not None
    }


def test_po_entries_are_all_translated() -> None:
    """Every .po entry has a non-empty English translation and none is fuzzy."""
    assert ENTRIES
    untranslated = [entry.msgid for entry in ENTRIES if not all(entry.msgstrs)]
    fuzzy = [entry.msgid for entry in ENTRIES if entry.fuzzy]

    assert untranslated == []
    assert fuzzy == []


def test_po_msgids_are_unique() -> None:
    """No msgid appears twice in the .po file."""
    msgids = [entry.msgid for entry in ENTRIES]

    assert len(msgids) == len(set(msgids))


def test_po_placeholders_match_their_msgid() -> None:
    """Each translation keeps exactly the %(name)s placeholders of its msgid."""
    placeholder = re.compile(r"%\((\w+)\)s")
    mismatched = [
        entry.msgid
        for entry in ENTRIES
        for msgstr in entry.msgstrs
        if set(placeholder.findall(msgstr)) != set(placeholder.findall(entry.msgid))
    ]

    assert mismatched == []


def test_compiled_catalog_matches_the_po_file() -> None:
    """Under English, gettext and ngettext return the .po translations (the .mo is fresh)."""
    stale: list[str] = []
    with translation.override("en"):
        for entry in ENTRIES:
            if entry.msgid_plural is None:
                if translation.gettext(entry.msgid) != entry.msgstrs[0]:
                    stale.append(entry.msgid)
            else:
                singular = translation.ngettext(entry.msgid, entry.msgid_plural, 1)
                plural = translation.ngettext(entry.msgid, entry.msgid_plural, 2)
                if (singular, plural) != entry.msgstrs:
                    stale.append(entry.msgid)

    assert stale == []


def test_template_strings_are_all_in_the_catalog() -> None:
    """Every string marked for translation in a public template has a .po entry."""
    marked = _template_msgids()

    assert {"Notre review", "Moins de volts, plus d'avis.", "%(count)s jeux"} <= marked
    assert sorted(marked - _po_msgids()) == []


def test_python_strings_are_all_in_the_catalog() -> None:
    """Every string marked with a gettext function in modules/ and config/ has a .po entry."""
    marked = _python_msgids()

    assert {"Plus récentes", "jeux/<int:game_id>/", "Capture d'écran de %(title)s"} <= marked
    assert sorted(marked - _po_msgids()) == []


def test_catalog_has_no_unused_entry() -> None:
    """Every .po entry is still used by a template or by the Python code."""
    used = _template_msgids() | _python_msgids()

    assert sorted(_po_msgids() - used) == []
