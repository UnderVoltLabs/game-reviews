import re
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from pytest_django import DjangoAssertNumQueries, Settings

from modules.games import services as games_services
from modules.games.services import GameMetadata, MediaFile
from modules.reviews import services as reviews_services
from modules.tags import services as tags_services

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32
PDF = b"%PDF-1.4\n%%EOF\n"
XSS = "<script>alert(1)</script>"
ESCAPED_XSS = "&lt;script&gt;alert(1)&lt;/script&gt;"
ALL_MEDIA_SPEC = [
    ("box_2d", PNG, "png"),
    ("box_3d", PNG, "png"),
    ("wheel", PNG, "png"),
    ("fanart", PNG, "jpg"),
    ("screenshot", PNG, "png"),
    ("screenshot", PNG, "png"),
    ("title_screen", PNG, "png"),
    ("support", PNG, "png"),
    ("video", MP4, "mp4"),
    ("manual", PDF, "pdf"),
]
SECTION_IDS = ("synopsis-titre", "galerie-titre", "video-titre")
SOURCE_DIR: dict[str, Path] = {}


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


BASE_METADATA = GameMetadata(
    screenscraper_id=3,
    screenscraper_system_id=1,
    title="Sonic the Hedgehog",
    platform="Megadrive",
    release_date=date(1991, 6, 23),
    publisher="Sega",
    developer="Sonic Team",
    players="1-2",
    synopsis="Le Dr Robotnik a volé les Émeraudes du Chaos.",
    community_rating=7.5,
)


def _full_game(media: list[MediaFile] | None = None, **overrides: Any) -> int:
    """Create a fully described game with media and genres; return its id."""
    saved = games_services.save_game_metadata(
        metadata=replace(BASE_METADATA, **overrides),
        media=[_media(*spec) for spec in ALL_MEDIA_SPEC] if media is None else media,
    )
    tags_services.set_game_genres(game_id=saved.game_id, names=["Plateforme", "Action"])
    return saved.game_id


def _html(client: Client, path: str) -> str:
    """GET a page and return its decoded body."""
    return client.get(path).content.decode()


# review cards


@pytest.mark.django_db
def test_review_cards_carry_game_id_year_box_3d_and_genres() -> None:
    """Home cards expose the game id, release year, box_3d URL and genres."""
    game_id = _full_game()
    reviews_services.create_review(game_id=game_id, scores={"jouabilite": 9})

    card = reviews_services.latest_review_cards()[0]

    assert card.game_id == game_id
    assert card.release_year == 1991
    assert card.box_3d_url is not None
    assert card.box_3d_url.startswith("/media/games/media/")
    assert [genre.name for genre in card.genres] == ["Action", "Plateforme"]


@pytest.mark.django_db
def test_review_card_of_a_bare_game_has_empty_extras() -> None:
    """A hand-made game gives a card with no year, no box_3d and no genre."""
    game = games_services.create_game(title="Manuel", platform="PC")
    reviews_services.create_review(game_id=game.pk, scores={"jouabilite": 5})

    card = reviews_services.latest_review_cards()[0]

    assert card.game_id == game.pk
    assert card.release_year is None
    assert card.box_3d_url is None
    assert card.genres == []


@pytest.mark.django_db
def test_review_cards_have_a_bounded_query_count(
    django_assert_max_num_queries: DjangoAssertNumQueries,
) -> None:
    """Building ten cards with genres and media takes at most five queries."""
    for index in range(10):
        game_id = _full_game(screenscraper_id=100 + index, title=f"Jeu {index}")
        reviews_services.create_review(game_id=game_id, scores={"jouabilite": index})

    with django_assert_max_num_queries(5):
        cards = reviews_services.latest_review_cards(limit=10)

    assert len(cards) == 10
    assert all(len(card.genres) == 2 for card in cards)


@pytest.mark.django_db
def test_home_page_query_count_does_not_grow_with_the_number_of_cards(client: Client) -> None:
    """The home page makes the same number of queries for 1 review as for 10 (no N+1)."""
    game_id = _full_game(screenscraper_id=100, title="Jeu 0")
    reviews_services.create_review(game_id=game_id, scores={"jouabilite": 5})
    with CaptureQueriesContext(connection) as small:
        assert client.get("/").status_code == 200

    for index in range(1, 10):
        game_id = _full_game(screenscraper_id=100 + index, title=f"Jeu {index}")
        reviews_services.create_review(game_id=game_id, scores={"jouabilite": index})
    with CaptureQueriesContext(connection) as large:
        response = client.get("/")

    assert response.status_code == 200
    assert len(large) <= len(small)
    assert len(large) <= 10


@pytest.mark.django_db
def test_home_card_shows_year_genres_box_and_game_link(client: Client) -> None:
    """A home card shows the release year, the genres, the 3D box and a link to the game page."""
    game_id = _full_game()
    reviews_services.create_review(game_id=game_id, scores={"jouabilite": 9})

    html = _html(client, "/")

    assert f'href="/jeux/{game_id}/"' in html
    assert ">1991<" in html
    assert 'href="/genres/plateforme/"' in html
    assert 'href="/genres/action/"' in html
    assert "/media/games/media/" in html


# game page: access


@pytest.mark.django_db
def test_game_page_known_game_is_200(client: Client) -> None:
    """The page of a known game answers 200 with its title."""
    game_id = _full_game()

    response = client.get(f"/jeux/{game_id}/")

    assert response.status_code == 200
    assert "Sonic the Hedgehog" in response.content.decode()


@pytest.mark.django_db
def test_game_page_is_public(client: Client) -> None:
    """The game page needs no login."""
    game_id = _full_game()

    assert client.get(f"/jeux/{game_id}/").status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize("path", ["/jeux/999999/", "/jeux/0/", "/jeux/abc/", "/jeux/-1/", "/jeux/"])
def test_game_page_unknown_or_malformed_id_is_404(client: Client, path: str) -> None:
    """An unknown or malformed game id gives a 404."""
    assert client.get(path).status_code == 404


# game page: content


@pytest.mark.django_db
def test_game_page_shows_every_section_with_full_data(client: Client) -> None:
    """A fully described game shows all sections and the sheet fields."""
    game_id = _full_game()
    reviews_services.create_review(
        game_id=game_id, scores={"graphismes": 9}, published_on=date(2026, 12, 1)
    )

    html = _html(client, f"/jeux/{game_id}/")

    assert "<h1" in html
    assert "Notre review" in html
    assert "Fiche" in html
    assert '<dt class="label">Plateforme</dt><dd>Megadrive</dd>' in html
    assert "23 juin 1991" in html
    assert '<dt class="label">Éditeur</dt><dd>Sega</dd>' in html
    assert '<dt class="label">Développeur</dt><dd>Sonic Team</dd>' in html
    assert '<dt class="label">Joueurs</dt><dd>1-2</dd>' in html
    assert "Note de la communauté" in html
    assert "7,5/10" in html
    assert '<dt class="label">Genres</dt>' in html
    assert 'href="/genres/plateforme/"' in html
    assert 'id="synopsis-titre"' in html
    assert "Le Dr Robotnik a volé les Émeraudes du Chaos." in html
    assert 'id="galerie-titre"' in html
    assert 'id="video-titre"' in html
    assert "Manuel (PDF)" in html
    assert 'aria-label="Note : 9 sur 10"' in html
    assert '<dt class="label">Graphismes</dt>' in html
    assert '<span class="criterion-score">9<' in html
    assert html.count("Non applicable") == 5
    assert "Pas encore de review pour ce jeu." not in html


@pytest.mark.django_db
def test_game_page_hides_empty_sections_with_minimal_data(client: Client) -> None:
    """A game with only a title and a platform hides every optional section."""
    game = games_services.create_game(title="Manuel", platform="PC")

    response = client.get(f"/jeux/{game.pk}/")

    html = response.content.decode()
    assert response.status_code == 200
    assert "Manuel" in html
    assert '<dt class="label">Plateforme</dt><dd>PC</dd>' in html
    for section in SECTION_IDS:
        assert f'id="{section}"' not in html
    for label in ("Date de sortie", "Éditeur", "Développeur", "Joueurs", "Note de la communauté"):
        assert f'<dt class="label">{label}</dt>' not in html
    assert '<dt class="label">Genres</dt>' not in html
    assert "Manuel (PDF)" not in html
    assert "<video" not in html
    assert 'class="game-cover"' not in html
    assert 'class="game-fanart' not in html
    assert 'class="game-wheel"' not in html


@pytest.mark.django_db
def test_game_page_shows_a_zero_community_rating(client: Client) -> None:
    """A community rating of 0 is shown, not mistaken for a missing one."""
    game_id = _full_game(media=[], community_rating=0)

    html = _html(client, f"/jeux/{game_id}/")

    assert "Note de la communauté" in html
    assert "0,0/10" in html


@pytest.mark.django_db
def test_game_page_gallery_only_when_it_has_images(client: Client) -> None:
    """The gallery shows when one of its kinds is present, and only then."""
    only_title = [_media("title_screen", PNG, "png")]
    with_gallery = _full_game(media=only_title)
    without = _full_game(media=[], screenscraper_id=4, title="Autre")

    assert 'id="galerie-titre"' in _html(client, f"/jeux/{with_gallery}/")
    assert 'id="galerie-titre"' not in _html(client, f"/jeux/{without}/")


@pytest.mark.django_db
def test_game_page_without_review_says_so(client: Client) -> None:
    """A game without review shows the empty message and no score disc."""
    game_id = _full_game()

    html = _html(client, f"/jeux/{game_id}/")

    assert "Pas encore de review pour ce jeu." in html
    assert "score-disc" not in html


@pytest.mark.django_db
def test_game_page_shows_the_latest_review(client: Client) -> None:
    """With several reviews, the most recent one is shown."""
    game_id = _full_game()
    reviews_services.create_review(
        game_id=game_id, scores={"jouabilite": 3}, published_on=date(2026, 1, 1)
    )
    reviews_services.create_review(
        game_id=game_id, scores={"jouabilite": 8}, published_on=date(2026, 6, 1)
    )

    html = _html(client, f"/jeux/{game_id}/")

    assert 'aria-label="Note : 8 sur 10"' in html
    assert 'aria-label="Note : 3 sur 10"' not in html


@pytest.mark.django_db
def test_game_page_shows_score_boundaries(client: Client) -> None:
    """Scores 0 and 10 are rendered as such."""
    zero = games_services.create_game(title="Zéro", platform="PC")
    ten = games_services.create_game(title="Dix", platform="PC")
    reviews_services.create_review(game_id=zero.pk, scores={"jouabilite": 0})
    reviews_services.create_review(game_id=ten.pk, scores={"jouabilite": 10})

    assert 'aria-label="Note : 0 sur 10"' in _html(client, f"/jeux/{zero.pk}/")
    assert 'aria-label="Note : 10 sur 10"' in _html(client, f"/jeux/{ten.pk}/")


@pytest.mark.django_db
def test_game_page_media_urls_are_local(client: Client) -> None:
    """The video source and the manual link point to /media/, and nothing remote is used."""
    game_id = _full_game()

    html = _html(client, f"/jeux/{game_id}/")

    assert re.search(r'<source src="/media/games/media/[0-9a-f]{32}\.mp4" type="video/mp4">', html)
    assert re.search(r'<a href="/media/games/media/[0-9a-f]{32}\.pdf"', html)
    assert len(re.findall(r'src="/media/games/media/[0-9a-f]{32}\.png"', html)) >= 4
    assert "screenscraper" not in html.lower()
    assert "api2" not in html
    assert re.findall(r'<(?:img|source|video)\b[^>]*\bsrc="(https?:[^"]*)"', html) == []
    assert re.findall(r'<a\b[^>]*\bhref="(https?:[^"]*)"[^>]*\bdownload', html) == []


@pytest.mark.django_db
def test_game_page_cover_prefers_box_3d_then_the_cover_image(client: Client) -> None:
    """The cover is the 3D box when present, else the 2D cover stored on the game."""
    with_3d = _full_game()
    only_2d = _full_game(
        media=[_media("box_2d", PNG, "jpg")],
        screenscraper_id=4,
        title="Deux D",
    )
    detail_3d = games_services.get_game_detail(with_3d)
    detail_2d = games_services.get_game_detail(only_2d)

    html_3d = _html(client, f"/jeux/{with_3d}/")
    html_2d = _html(client, f"/jeux/{only_2d}/")

    assert f'src="{detail_3d.media["box_3d"][0]}" alt="Jaquette de Sonic the Hedgehog"' in html_3d
    assert f'src="{detail_2d.image_url}" alt="Jaquette de Deux D"' in html_2d


@pytest.mark.django_db
def test_game_page_service_cover_url_prefers_box_3d() -> None:
    """GamePage.cover_url is the first box_3d, else the plain cover, else None."""
    with_3d = _full_game()
    only_2d = _full_game(media=[_media("box_2d", PNG, "png")], screenscraper_id=4, title="Deux D")
    bare = _full_game(media=[], screenscraper_id=5, title="Nu")

    page_3d = reviews_services.game_page(game_id=with_3d)
    page_2d = reviews_services.game_page(game_id=only_2d)
    page_bare = reviews_services.game_page(game_id=bare)

    assert page_3d.cover_url == page_3d.detail.media["box_3d"][0]
    assert page_2d.cover_url == page_2d.detail.image_url
    assert page_2d.cover_url is not None
    assert page_bare.cover_url is None


@pytest.mark.django_db
def test_game_page_hero_fanart_is_decorative(client: Client) -> None:
    """The hero fanart has an empty alt (decorative); the wheel and the cover keep a text alt."""
    game_id = _full_game()

    html = _html(client, f"/jeux/{game_id}/")

    assert re.search(r'<img src="/media/[^"]+" alt="" class="game-fanart', html)
    assert "Illustration de" not in html
    assert 'alt="Logo de Sonic the Hedgehog"' in html
    assert 'alt="Jaquette de Sonic the Hedgehog"' in html


@pytest.mark.django_db
def test_game_page_escapes_user_and_remote_text(client: Client) -> None:
    """A script in the synopsis, title, publisher, genre or review is escaped."""
    game_id = _full_game(title=XSS, synopsis=XSS, publisher=XSS, developer=XSS, players=XSS)
    tags_services.set_game_genres(game_id=game_id, names=[XSS])
    reviews_services.create_review(game_id=game_id, scores={"jouabilite": 5})

    html = _html(client, f"/jeux/{game_id}/")

    assert XSS not in html
    assert html.count(ESCAPED_XSS) >= 6


@pytest.mark.django_db
def test_game_page_title_cannot_break_out_of_an_attribute(client: Client) -> None:
    """A title with quotes stays inside the alt attribute."""
    game_id = _full_game(title='x" onerror="alert(1)')

    html = _html(client, f"/jeux/{game_id}/")

    assert 'onerror="alert(1)' not in html
    assert "&quot; onerror=&quot;alert(1)" in html


@pytest.mark.django_db
def test_game_page_linebreaks_in_the_synopsis_become_br(client: Client) -> None:
    """Line breaks of the synopsis are rendered as <br>, the rest stays escaped."""
    game_id = _full_game(synopsis="Ligne un.\nLigne <b>deux</b>.")

    html = _html(client, f"/jeux/{game_id}/")

    assert "Ligne un.<br>Ligne &lt;b&gt;deux&lt;/b&gt;." in html


# admin


def _superuser(client: Client) -> User:
    """Log a superuser in."""
    user = User.objects.create_superuser("admin", "admin@example.com", "pw")
    client.force_login(user)
    return user


@pytest.mark.django_db
def test_review_changelist_has_the_screenscraper_button(client: Client) -> None:
    """The review changelist links to the ScreenScraper search."""
    _superuser(client)

    response = client.get("/admin/reviews/review/")

    html = response.content.decode()
    assert response.status_code == 200
    assert "Ajouter depuis ScreenScraper" in html
    assert 'href="/admin/screenscraper/"' in html


@pytest.mark.django_db
def test_review_add_form_preselects_the_game(client: Client) -> None:
    """/admin/reviews/review/add/?game=<id> shows the game selected."""
    game_id = _full_game()
    other = _full_game(screenscraper_id=4, title="Autre jeu")
    _superuser(client)

    response = client.get(f"/admin/reviews/review/add/?game={game_id}")

    html = response.content.decode()
    assert response.status_code == 200
    assert f'<option value="{game_id}" selected>' in html
    assert f'<option value="{other}" selected>' not in html
    assert "Sonic the Hedgehog" in html


@pytest.mark.django_db
def test_review_add_form_without_game_param_selects_nothing(client: Client) -> None:
    """Without ?game= no game is preselected."""
    game_id = _full_game()
    _superuser(client)

    html = client.get("/admin/reviews/review/add/").content.decode()

    assert f'<option value="{game_id}" selected>' not in html


@pytest.mark.django_db
@pytest.mark.parametrize("value", ["999999", "abc", ""])
def test_review_add_form_with_a_bad_game_param_still_opens(client: Client, value: str) -> None:
    """An unknown or malformed ?game= value does not break the add form."""
    _superuser(client)

    response = client.get("/admin/reviews/review/add/", {"game": value})

    assert response.status_code == 200


@pytest.mark.django_db
def test_game_change_form_shows_refresh_only_for_imported_games(client: Client) -> None:
    """The refresh button shows for a game with a ScreenScraper id, not for a hand-made one."""
    imported = _full_game()
    manual = games_services.create_game(title="Manuel", platform="PC")
    _superuser(client)

    imported_html = client.get(f"/admin/games/game/{imported}/change/").content.decode()
    manual_response = client.get(f"/admin/games/game/{manual.pk}/change/")

    assert "Rafraîchir depuis ScreenScraper" in imported_html
    assert f'action="/admin/screenscraper/actualiser/{imported}/"' in imported_html
    assert manual_response.status_code == 200
    manual_html = manual_response.content.decode()
    assert "Rafraîchir depuis ScreenScraper" not in manual_html
    assert "/admin/screenscraper/actualiser/" not in manual_html


@pytest.mark.django_db
def test_admin_pages_redirect_anonymous_to_login(client: Client) -> None:
    """The review add form and the game change form need a login."""
    game_id = _full_game()

    for path in (
        f"/admin/reviews/review/add/?game={game_id}",
        f"/admin/games/game/{game_id}/change/",
        "/admin/reviews/review/",
    ):
        response = client.get(path)
        assert response.status_code == 302
        assert response["Location"].startswith("/admin/login/")
