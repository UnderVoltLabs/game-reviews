import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse
from django.utils import translation
from pytest_django import DjangoAssertNumQueries

from modules.games import services as games_services
from modules.tags import services as tags_services
from modules.tags.models import Tag
from tests.admin_login import login_verified

XSS = "<script>alert(1)</script>"
ESCAPED_XSS = "&lt;script&gt;alert(1)&lt;/script&gt;"


def _link(slug: str, *game_titles: str) -> None:
    """Create a tag and attach new PC games with the given titles to it."""
    tags_services.create_tag(name=slug.capitalize(), slug=slug)
    for title in game_titles:
        game = games_services.create_game(title=title, platform="PC")
        tags_services.add_game_to_tag(slug=slug, game_id=game.pk)


# services: create_tag


@pytest.mark.django_db
def test_create_tag() -> None:
    """A valid tag is saved."""
    tag = tags_services.create_tag(name="Action", slug="action")

    assert tag.pk is not None
    assert tag.name == "Action"
    assert tag.slug == "action"


@pytest.mark.django_db
def test_create_tag_rejects_duplicate_name() -> None:
    """A duplicate name raises ValidationError and saves nothing more."""
    tags_services.create_tag(name="Action", slug="action")

    with pytest.raises(ValidationError):
        tags_services.create_tag(name="Action", slug="action-2")

    assert len(tags_services.list_tags()) == 1


@pytest.mark.django_db
def test_create_tag_rejects_duplicate_slug() -> None:
    """A duplicate slug raises ValidationError and saves nothing more."""
    tags_services.create_tag(name="Action", slug="action")

    with pytest.raises(ValidationError):
        tags_services.create_tag(name="Aventure", slug="action")

    assert len(tags_services.list_tags()) == 1


@pytest.mark.django_db
@pytest.mark.parametrize("slug", ["Not a slug", "avec/slash", "", "é!"])
def test_create_tag_rejects_invalid_slug(slug: str) -> None:
    """An invalid slug raises ValidationError and nothing is saved."""
    with pytest.raises(ValidationError):
        tags_services.create_tag(name="Action", slug=slug)

    assert tags_services.list_tags() == []


@pytest.mark.django_db
def test_create_tag_rejects_empty_and_too_long_name() -> None:
    """An empty name and a name over 50 characters are rejected."""
    with pytest.raises(ValidationError):
        tags_services.create_tag(name="", slug="vide")
    with pytest.raises(ValidationError):
        tags_services.create_tag(name="x" * 51, slug="long")

    assert tags_services.list_tags() == []


# services: list_tags / get_tag


@pytest.mark.django_db
def test_list_tags_counts_and_orders_by_name() -> None:
    """Tags are ordered by name with the right game counts."""
    _link("rpg", "A", "B")
    _link("action", "C")
    tags_services.create_tag(name="Zen", slug="zen")

    tags = tags_services.list_tags()

    assert [(t.name, t.slug, t.game_count) for t in tags] == [
        ("Action", "action", 1),
        ("Rpg", "rpg", 2),
        ("Zen", "zen", 0),
    ]


@pytest.mark.django_db
def test_list_tags_empty() -> None:
    """With no tag, the list is empty."""
    assert tags_services.list_tags() == []


@pytest.mark.django_db
def test_tag_detail_unknown_raises() -> None:
    """An unknown slug raises TagNotFoundError."""
    with pytest.raises(tags_services.TagNotFoundError):
        tags_services.tag_detail(slug="inconnu")


# services: tag_detail


@pytest.mark.django_db
def test_tag_detail_returns_name_and_slug() -> None:
    """The detail carries the tag's name and slug."""
    tags_services.create_tag(name="Action", slug="action")

    detail = tags_services.tag_detail(slug="action")

    assert detail.name == "Action"
    assert detail.slug == "action"


@pytest.mark.django_db
def test_tag_detail_only_its_games_sorted_by_title() -> None:
    """Only the tag's games are returned, sorted by title."""
    _link("action", "Zelda", "Alpha", "Mario")
    _link("rpg", "Autre")

    games = tags_services.tag_detail(slug="action").games

    assert [game.title for game in games] == ["Alpha", "Mario", "Zelda"]
    assert all(game.platform == "PC" for game in games)


@pytest.mark.django_db
def test_tag_detail_without_games() -> None:
    """A tag with no game gives an empty list."""
    tags_services.create_tag(name="Vide", slug="vide")

    assert tags_services.tag_detail(slug="vide").games == []


# services: add_game_to_tag


@pytest.mark.django_db
def test_add_game_to_tag_unknown_game_raises() -> None:
    """An unknown game raises GameNotFoundError."""
    tags_services.create_tag(name="Action", slug="action")

    with pytest.raises(games_services.GameNotFoundError):
        tags_services.add_game_to_tag(slug="action", game_id=999999)

    assert tags_services.list_tags()[0].game_count == 0


@pytest.mark.django_db
def test_add_game_to_tag_unknown_tag_raises() -> None:
    """An unknown tag raises TagNotFoundError."""
    game = games_services.create_game(title="A", platform="PC")

    with pytest.raises(tags_services.TagNotFoundError):
        tags_services.add_game_to_tag(slug="inconnu", game_id=game.pk)


@pytest.mark.django_db
def test_add_game_to_tag_twice_is_idempotent() -> None:
    """Adding the same game twice keeps a single link."""
    tags_services.create_tag(name="Action", slug="action")
    game = games_services.create_game(title="A", platform="PC")

    tags_services.add_game_to_tag(slug="action", game_id=game.pk)
    tags_services.add_game_to_tag(slug="action", game_id=game.pk)

    assert tags_services.list_tags()[0].game_count == 1
    assert [g.title for g in tags_services.tag_detail(slug="action").games] == ["A"]


# services: set_game_genres


def _genre_names(game_id: int) -> list[str]:
    """Return the names of the genres of a game, sorted as tags_for_games returns them."""
    return [tag.name for tag in tags_services.tags_for_games([game_id])[game_id]]


@pytest.mark.django_db
def test_set_game_genres_creates_and_links() -> None:
    """Missing genres are created with a slugified name and linked to the game."""
    game = games_services.create_game(title="A", platform="PC")

    tags_services.set_game_genres(game_id=game.pk, names=["Plateforme", "Jeu de rôle"])

    tags = {tag.name: tag for tag in tags_services.list_tags()}
    assert set(tags) == {"Plateforme", "Jeu de rôle"}
    assert tags["Plateforme"].slug == "plateforme"
    assert tags["Jeu de rôle"].slug == "jeu-de-role"
    assert all(tag.game_count == 1 for tag in tags.values())
    assert _genre_names(game.pk) == ["Jeu de rôle", "Plateforme"]


@pytest.mark.django_db
def test_set_game_genres_is_case_insensitive_about_duplicates() -> None:
    """Names that differ only by case make a single tag."""
    game = games_services.create_game(title="A", platform="PC")

    tags_services.set_game_genres(game_id=game.pk, names=["Action", "action", "ACTION", " Action "])

    assert [(t.name, t.game_count) for t in tags_services.list_tags()] == [("Action", 1)]


@pytest.mark.django_db
def test_set_game_genres_reuses_existing_tag_by_name() -> None:
    """An existing tag is found by name, whatever the case, and not duplicated."""
    existing = tags_services.create_tag(name="Action", slug="action")
    game = games_services.create_game(title="A", platform="PC")

    tags_services.set_game_genres(game_id=game.pk, names=["ACTION"])

    tags = tags_services.list_tags()
    assert [(t.name, t.slug, t.game_count) for t in tags] == [("Action", "action", 1)]
    assert existing.pk is not None


@pytest.mark.django_db
def test_set_game_genres_reuses_existing_tag_by_slug() -> None:
    """A tag whose slug matches the slugified name is reused, keeping its own name."""
    tags_services.create_tag(name="RPG", slug="role-playing")
    game = games_services.create_game(title="A", platform="PC")

    tags_services.set_game_genres(game_id=game.pk, names=["Role Playing"])

    assert [(t.name, t.slug, t.game_count) for t in tags_services.list_tags()] == [
        ("RPG", "role-playing", 1)
    ]


@pytest.mark.django_db
def test_set_game_genres_slug_clash_never_makes_two_tags_with_one_slug() -> None:
    """Two names with the same slug end up on a single tag (the slug is unique)."""
    game = games_services.create_game(title="A", platform="PC")

    tags_services.set_game_genres(game_id=game.pk, names=["Sci-Fi", "Sci Fi"])

    tags = tags_services.list_tags()
    assert len(tags) == 1
    assert tags[0].slug == "sci-fi"
    assert tags[0].game_count == 1


@pytest.mark.django_db
def test_set_game_genres_is_idempotent() -> None:
    """Calling it twice with the same names keeps one tag and one link each."""
    game = games_services.create_game(title="A", platform="PC")

    tags_services.set_game_genres(game_id=game.pk, names=["Action", "Plateforme"])
    tags_services.set_game_genres(game_id=game.pk, names=["Action", "Plateforme"])

    assert [(t.name, t.game_count) for t in tags_services.list_tags()] == [
        ("Action", 1),
        ("Plateforme", 1),
    ]


@pytest.mark.django_db
def test_set_game_genres_never_unlinks_manual_genres() -> None:
    """Genres attached by hand stay linked when other genres are set."""
    tags_services.create_tag(name="Culte", slug="culte")
    game = games_services.create_game(title="A", platform="PC")
    tags_services.add_game_to_tag(slug="culte", game_id=game.pk)

    tags_services.set_game_genres(game_id=game.pk, names=["Action"])
    tags_services.set_game_genres(game_id=game.pk, names=[])

    assert _genre_names(game.pk) == ["Action", "Culte"]


@pytest.mark.django_db
def test_set_game_genres_only_links_the_given_game() -> None:
    """Another game keeps its own genres and is not linked to the new ones."""
    first = games_services.create_game(title="A", platform="PC")
    other = games_services.create_game(title="B", platform="PC")

    tags_services.set_game_genres(game_id=first.pk, names=["Action"])

    assert _genre_names(first.pk) == ["Action"]
    assert _genre_names(other.pk) == []


@pytest.mark.django_db
def test_set_game_genres_unknown_game_raises() -> None:
    """An unknown game raises GameNotFoundError and creates no tag."""
    with pytest.raises(games_services.GameNotFoundError):
        tags_services.set_game_genres(game_id=999999, names=["Action"])

    assert tags_services.list_tags() == []


@pytest.mark.django_db
def test_set_game_genres_ignores_empty_names() -> None:
    """Empty and blank names are skipped; only empty names change nothing."""
    game = games_services.create_game(title="A", platform="PC")

    tags_services.set_game_genres(game_id=game.pk, names=["", "   ", "Action"])
    tags_services.set_game_genres(game_id=game.pk, names=["", " "])

    assert _genre_names(game.pk) == ["Action"]
    assert len(tags_services.list_tags()) == 1


@pytest.mark.django_db
def test_set_game_genres_truncates_names_over_50_characters() -> None:
    """A name over 50 characters is cut to 50 instead of failing."""
    game = games_services.create_game(title="A", platform="PC")

    tags_services.set_game_genres(game_id=game.pk, names=["x" * 60])
    tags_services.set_game_genres(game_id=game.pk, names=["y" * 50])

    assert sorted(len(name) for name in _genre_names(game.pk)) == [50, 50]
    assert "x" * 50 in _genre_names(game.pk)


@pytest.mark.django_db
def test_set_game_genres_name_without_slug_characters_gets_a_fallback_slug() -> None:
    """A name that slugifies to nothing still makes a valid tag."""
    game = games_services.create_game(title="A", platform="PC")

    tags_services.set_game_genres(game_id=game.pk, names=["!!!"])

    tags = tags_services.list_tags()
    assert len(tags) == 1
    assert tags[0].name == "!!!"
    assert tags[0].slug != ""


# services: set_game_genres, English names


def _english_genre_names(game_id: int) -> list[str]:
    """Return the genre names of a game as the English site shows them."""
    with translation.override("en"):
        return _genre_names(game_id)


@pytest.mark.django_db
def test_set_game_genres_fills_english_names() -> None:
    """New genres get their English name, stripped; French pages keep the French name."""
    game = games_services.create_game(title="A", platform="PC")

    tags_services.set_game_genres(
        game_id=game.pk,
        names=["Plateforme", "Course"],
        english_names={"Plateforme": "  Platform  ", "Course": "Racing"},
    )

    assert _english_genre_names(game.pk) == ["Platform", "Racing"]
    with translation.override("fr"):
        assert _genre_names(game.pk) == ["Course", "Plateforme"]


@pytest.mark.django_db
def test_set_game_genres_fills_the_english_name_of_an_existing_tag() -> None:
    """An existing tag without an English name gets one on the next call."""
    game = games_services.create_game(title="A", platform="PC")
    tags_services.set_game_genres(game_id=game.pk, names=["Plateforme"])
    assert _english_genre_names(game.pk) == ["Plateforme"]

    tags_services.set_game_genres(
        game_id=game.pk, names=["Plateforme"], english_names={"Plateforme": "Platform"}
    )

    assert _english_genre_names(game.pk) == ["Platform"]


@pytest.mark.django_db
def test_set_game_genres_never_overwrites_an_admin_typed_english_name(client: Client) -> None:
    """An English name typed in the admin survives an import that brings another one."""
    tag = tags_services.create_tag(name="Plateforme", slug="plateforme")
    game = games_services.create_game(title="A", platform="PC")
    admin = get_user_model().objects.create_superuser("admin", "admin@example.com", "pw")
    login_verified(client, admin)
    response = client.post(
        reverse("admin:tags_tag_change", args=[tag.pk]),
        {"name": "Plateforme", "name_en": "Platformer", "slug": "plateforme", "games": []},
    )
    assert response.status_code == 302

    tags_services.set_game_genres(
        game_id=game.pk, names=["Plateforme"], english_names={"Plateforme": "Platform"}
    )

    assert _english_genre_names(game.pk) == ["Platformer"]


@pytest.mark.django_db
def test_set_game_genres_matches_english_names_case_insensitively() -> None:
    """The English name is found whatever the case of its key or of the stored tag name."""
    tags_services.create_tag(name="Plateforme", slug="plateforme")
    game = games_services.create_game(title="A", platform="PC")

    tags_services.set_game_genres(
        game_id=game.pk, names=["plateforme"], english_names={"PLATEFORME": "Platform"}
    )

    assert _english_genre_names(game.pk) == ["Platform"]
    assert [t.name for t in tags_services.list_tags()] == ["Plateforme"]


@pytest.mark.django_db
def test_set_game_genres_truncates_english_names_to_50_characters() -> None:
    """An English name over 50 characters is cut to 50 instead of failing."""
    game = games_services.create_game(title="A", platform="PC")

    tags_services.set_game_genres(
        game_id=game.pk, names=["Plateforme"], english_names={"Plateforme": "e" * 60}
    )

    assert _english_genre_names(game.pk) == ["e" * 50]


@pytest.mark.django_db
def test_set_game_genres_english_name_of_a_truncated_genre() -> None:
    """A genre name cut to 50 characters still gets the English name given for it."""
    game = games_services.create_game(title="A", platform="PC")
    long_name = "Jeu de plates-formes et d'action en défilement horizontal"
    assert len(long_name) > 50

    tags_services.set_game_genres(
        game_id=game.pk, names=[long_name], english_names={long_name: "Side-scroller"}
    )

    assert _english_genre_names(game.pk) == ["Side-scroller"]


@pytest.mark.django_db
def test_set_game_genres_ignores_blank_and_unknown_english_names() -> None:
    """A blank English name is not stored; one for a name not given creates no tag."""
    game = games_services.create_game(title="A", platform="PC")

    tags_services.set_game_genres(
        game_id=game.pk,
        names=["Plateforme"],
        english_names={"Plateforme": "   ", "Course": "Racing"},
    )

    assert _english_genre_names(game.pk) == ["Plateforme"]
    assert [t.name for t in tags_services.list_tags()] == ["Plateforme"]


@pytest.mark.django_db
def test_set_game_genres_validates_a_tag_before_storing_its_english_name() -> None:
    """An invalid stored tag makes the English fill raise; nothing is linked or saved."""
    # A legacy row no service would accept (invalid slug), written straight to the table.
    Tag.objects.create(name="Plateforme", slug="pas un slug")
    game = games_services.create_game(title="A", platform="PC")

    with pytest.raises(ValidationError):
        tags_services.set_game_genres(
            game_id=game.pk, names=["Plateforme"], english_names={"Plateforme": "Platform"}
        )

    assert _genre_names(game.pk) == []
    with translation.override("en"):
        assert [t.name for t in tags_services.list_tags()] == ["Plateforme"]


# services: tags_for_games


@pytest.mark.django_db
def test_tags_for_games_every_id_is_a_key() -> None:
    """Every requested id is a key, with an empty list when it has no tag or does not exist."""
    tagged = games_services.create_game(title="A", platform="PC")
    bare = games_services.create_game(title="B", platform="PC")
    tags_services.set_game_genres(game_id=tagged.pk, names=["Action"])

    result = tags_services.tags_for_games([tagged.pk, bare.pk, 999999])

    assert set(result) == {tagged.pk, bare.pk, 999999}
    assert [t.name for t in result[tagged.pk]] == ["Action"]
    assert result[bare.pk] == []
    assert result[999999] == []


@pytest.mark.django_db
def test_tags_for_games_empty_input() -> None:
    """No ids gives an empty dict."""
    assert tags_services.tags_for_games([]) == {}


@pytest.mark.django_db
def test_tags_for_games_sorted_by_name_with_counts() -> None:
    """Tags are sorted by name (case-insensitive) and carry their game count."""
    first = games_services.create_game(title="A", platform="PC")
    second = games_services.create_game(title="B", platform="PC")
    tags_services.set_game_genres(game_id=first.pk, names=["Beta", "alpha", "Charlie"])
    tags_services.set_game_genres(game_id=second.pk, names=["Beta"])

    tags = tags_services.tags_for_games([first.pk, second.pk])

    assert [t.name for t in tags[first.pk]] == ["alpha", "Beta", "Charlie"]
    assert [t.game_count for t in tags[first.pk]] == [1, 2, 1]
    assert [t.name for t in tags[second.pk]] == ["Beta"]


@pytest.mark.django_db
def test_tags_for_games_uses_at_most_two_queries(
    django_assert_max_num_queries: DjangoAssertNumQueries,
) -> None:
    """Fetching the tags of many games costs at most two queries."""
    ids: list[int] = []
    for index in range(6):
        game = games_services.create_game(title=f"G{index}", platform="PC")
        tags_services.set_game_genres(game_id=game.pk, names=["Action", f"Genre {index}"])
        ids.append(game.pk)

    with django_assert_max_num_queries(2):
        result = tags_services.tags_for_games(ids)

    assert all(len(result[game_id]) == 2 for game_id in ids)


# views


@pytest.mark.django_db
def test_list_view_shows_names_and_counts(client: Client) -> None:
    """The list page shows each genre with its game count."""
    _link("action", "A", "B")
    _link("rpg", "C")

    response = client.get("/genres/")
    html = response.content.decode()

    assert response.status_code == 200
    assert "Action" in html
    assert "2 jeux" in html
    assert "1 jeu<" in html
    assert 'href="/genres/action/"' in html


@pytest.mark.django_db
def test_list_view_empty_state(client: Client) -> None:
    """With no genre, the empty state shows."""
    response = client.get("/genres/")

    assert response.status_code == 200
    assert "Aucun genre pour le moment." in response.content.decode()


@pytest.mark.django_db
def test_detail_view_lists_titles_and_platforms(client: Client) -> None:
    """The detail page lists the genre's games with their platform."""
    tags_services.create_tag(name="Action", slug="action")
    game = games_services.create_game(title="Neon Drift", platform="Switch")
    tags_services.add_game_to_tag(slug="action", game_id=game.pk)
    other = games_services.create_game(title="Hors Genre", platform="PC")
    assert other.pk is not None

    response = client.get("/genres/action/")
    html = response.content.decode()

    assert response.status_code == 200
    assert "Neon Drift" in html
    assert "Switch" in html
    assert "Hors Genre" not in html
    assert '<h1 id="genre"' in html
    assert ">Action</h1>" in html


@pytest.mark.django_db
def test_detail_view_empty_state(client: Client) -> None:
    """A genre without games shows its empty state."""
    tags_services.create_tag(name="Vide", slug="vide")

    html = client.get("/genres/vide/").content.decode()

    assert "Aucun jeu dans ce genre pour le moment." in html


@pytest.mark.django_db
def test_detail_view_unknown_slug_is_404(client: Client) -> None:
    """An unknown slug gives a 404."""
    assert client.get("/genres/inconnu/").status_code == 404


@pytest.mark.django_db
def test_genres_tab_current_only_on_genres_pages(client: Client) -> None:
    """The Genres tab carries aria-current on /genres/ pages and nowhere else."""
    tags_services.create_tag(name="Action", slug="action")
    current = '<a href="/genres/" class="tab" aria-current="page">Genres</a>'
    idle = '<a href="/genres/" class="tab">Genres</a>'

    assert current in client.get("/genres/").content.decode()
    assert current in client.get("/genres/action/").content.decode()
    for path in ("/", "/stats/plateformes/", "/filtres/"):
        html = client.get(path).content.decode()
        assert current not in html
        assert idle in html


@pytest.mark.django_db
def test_views_escape_tag_name_and_game_title(client: Client) -> None:
    """A tag name and a game title with a script tag are escaped."""
    tags_services.create_tag(name=XSS, slug="xss")
    game = games_services.create_game(title=XSS, platform="PC")
    tags_services.add_game_to_tag(slug="xss", game_id=game.pk)

    for path in ("/genres/", "/genres/xss/"):
        html = client.get(path).content.decode()
        assert XSS not in html
        assert ESCAPED_XSS in html


# admin


@pytest.mark.django_db
def test_admin_superuser_opens_tag_pages(client: Client) -> None:
    """A superuser opens the tag changelist and the add page."""
    admin = get_user_model().objects.create_superuser("admin", "admin@example.com", "pw")
    login_verified(client, admin)

    assert client.get(reverse("admin:tags_tag_changelist")).status_code == 200
    assert client.get(reverse("admin:tags_tag_add")).status_code == 200


@pytest.mark.django_db
def test_admin_anonymous_is_redirected_to_login(client: Client) -> None:
    """An anonymous visitor is redirected to the admin login."""
    for name in ("admin:tags_tag_changelist", "admin:tags_tag_add"):
        response = client.get(reverse(name))

        assert response.status_code == 302
        assert "/login/" in response["Location"]
