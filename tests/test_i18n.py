"""French and English: the translation catalog, the URLs, the switcher and every public page."""

import ast
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest
from django.http import HttpRequest
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import translation
from django.utils.translation.template import templatize
from pytest_django import Settings

from config.context_processors import language_links
from config.i18n import localized
from modules.games import services as games_services
from modules.games.services import GameMetadata, MediaFile
from modules.reviews import services as reviews_services
from modules.tags import services as tags_services

ROOT = Path(__file__).resolve().parent.parent
PO_PATH = ROOT / "locale" / "en" / "LC_MESSAGES" / "django.po"
# Admin pages stay French: their templates are not translated.
UNTRANSLATED_TEMPLATE_DIRS = frozenset({"admin", "catalog"})
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
MEDIA_SPEC = [
    ("box_2d", PNG, "png"),
    ("box_3d", PNG, "png"),
    ("wheel", PNG, "png"),
    ("fanart", PNG, "jpg"),
    ("screenshot", PNG, "png"),
    ("title_screen", PNG, "png"),
    ("support", PNG, "png"),
    ("video", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32, "mp4"),
    ("manual", b"%PDF-1.4\n%%EOF\n", "pdf"),
]


@pytest.fixture(autouse=True)
def reset_language() -> Iterator[None]:
    """Drop the language a /en/ request activated, so later tests start in French."""
    yield
    translation.deactivate()


@pytest.fixture
def game_id(settings: Settings, tmp_path: Path) -> int:
    """Create Sonic with every media, a Plateforme/Platform genre and a review; return its id."""
    settings.MEDIA_ROOT = tmp_path / "media"
    media = []
    for kind, content, extension in MEDIA_SPEC:
        path = tmp_path / f"{uuid4().hex}.src"
        path.write_bytes(content)
        media.append(MediaFile(kind=kind, path=path, extension=extension))
    saved = games_services.save_game_metadata(
        metadata=GameMetadata(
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
            synopsis_en="Dr. Robotnik has stolen the Chaos Emeralds.",
        ),
        media=media,
    )
    tags_services.set_game_genres(
        game_id=saved.game_id, names=["Plateforme"], english_names={"Plateforme": "Platform"}
    )
    reviews_services.create_review(
        game_id=saved.game_id, scores={"jouabilite": 7, "graphismes": 9, "duree-de-vie": None}
    )
    return saved.game_id


def _switcher(html: str) -> dict[str, str]:
    """Map each language code of the language switcher to the opening tag of its link."""
    match = re.search(r'<nav\b[^>]*\bid="lang-switch"[^>]*>(.*?)</nav>', html, re.S)
    assert match is not None
    tags = re.findall(r"<a\b[^>]*>", match.group(1))
    return {re.findall(r'\bhreflang="([^"]*)"', tag)[0]: tag for tag in tags}


def _href(tag: str) -> str:
    """Return the href of an opening tag."""
    return re.findall(r'\bhref="([^"]*)"', tag)[0]


# smoke tests: every public page in both languages


PUBLIC_PAGES = [
    ("/", "/en/"),
    ("/jeux/{id}/", "/en/games/{id}/"),
    ("/stats/", "/en/stats/"),
    ("/stats/resume/", "/en/stats/summary/"),
    ("/genres/", "/en/genres/"),
    ("/genres/plateforme/", "/en/genres/plateforme/"),
    ("/filtres/?plateforme=Megadrive&tri=score_desc", "/en/filters/?tri=score_asc"),
    ("/filtres/formulaire/", "/en/filters/form/"),
]


@pytest.mark.django_db
@pytest.mark.parametrize("path", [path for pair in PUBLIC_PAGES for path in pair])
def test_every_public_page_answers_in_both_languages(
    client: Client, game_id: int, path: str
) -> None:
    """Each public page and fragment answers 200 in French and English with seeded data."""
    response = client.get(path.format(id=game_id))

    assert response.status_code == 200, path


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("path", "target"), [("/stats/plateformes/", "/stats/"), ("/en/stats/platforms/", "/en/stats/")]
)
def test_old_platforms_page_redirects_permanently(client: Client, path: str, target: str) -> None:
    """The old platforms page is a 301 to the stats page in the same language."""
    response = client.get(path)

    assert response.status_code == 301
    assert response["Location"] == target


# URLs and language links


@pytest.mark.parametrize(
    ("name", "args", "french", "english"),
    [
        ("reviews:game", [7], "/jeux/7/", "/en/games/7/"),
        ("stats:summary", [], "/stats/resume/", "/en/stats/summary/"),
        ("filters:results", [], "/filtres/", "/en/filters/"),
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
def test_mixed_language_urls_are_not_found(client: Client, game_id: int) -> None:
    """A French path under /en/, an English path without it, or a prefixed admin is a 404."""
    for path in (f"/en/jeux/{game_id}/", f"/games/{game_id}/", "/en/admin/"):
        assert client.get(path).status_code == 404, path


@pytest.mark.django_db
def test_admin_stays_french_whatever_the_browser_language(client: Client) -> None:
    """The admin, outside i18n_patterns, stays French even for an English browser."""
    html = client.get("/admin/login/", headers={"Accept-Language": "en"}).content.decode()

    assert 'lang="fr"' in html


@pytest.mark.django_db
def test_switcher_and_alternates_link_both_versions(client: Client, game_id: int) -> None:
    """The switcher marks the current language and both hreflang links are absolute."""
    french = client.get(f"/jeux/{game_id}/").content.decode()
    english = client.get(f"/en/games/{game_id}/").content.decode()

    for html, current in ((french, "fr"), (english, "en")):
        links = _switcher(html)
        assert _href(links["fr"]) == f"/jeux/{game_id}/"
        assert _href(links["en"]) == f"/en/games/{game_id}/"
        assert 'aria-current="true"' in links[current]
        assert f'<html lang="{current}">' in html
    alternates = re.findall(r'<link rel="alternate" hreflang="([^"]*)" href="([^"]*)"', french)
    assert dict(alternates) == {
        "fr": f"http://testserver/jeux/{game_id}/",
        "en": f"http://testserver/en/games/{game_id}/",
        "x-default": f"http://testserver/jeux/{game_id}/",
    }


def _hostile_request(path: str) -> HttpRequest:
    """Return a request whose path is set raw, past RequestFactory's normalization."""
    request = RequestFactory().get("/x", HTTP_HOST="testserver")
    request.path = request.path_info = path
    return request


@pytest.mark.parametrize("language", ["fr", "en"])
def test_language_links_never_point_to_another_host(language: str) -> None:
    """Paths a browser reads as another host (//host, ///host, /\\host) never reach the links."""
    for path in ("//evil.com/x", "///evil.com/x", "/\\evil.com/x"):
        with translation.override(language):
            links = language_links(_hostile_request(path))["language_links"]

        for link in links:
            assert link.url.startswith("/"), link
            assert not link.url.startswith("//"), link
            assert "\\" not in link.url, link
            assert link.absolute_url.startswith("http://testserver/"), link


@pytest.mark.parametrize(
    ("language", "text_en", "expected"),
    [("fr", "Hello", "Bonjour"), ("en", "Hello", "Hello"), ("en", "", "Bonjour")],
)
def test_localized_falls_back_to_french(language: str, text_en: str, expected: str) -> None:
    """localized returns the English text only under English and when it is not empty."""
    with translation.override(language):
        assert localized("Bonjour", text_en) == expected


# translation catalog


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


def _template_msgids() -> set[str]:
    """Return every msgid (singular and plural) marked in the public templates."""
    paths = [*(ROOT / "templates").rglob("*.html"), *ROOT.glob("modules/*/templates/**/*.html")]
    found: set[str] = set()
    for path in paths:
        if UNTRANSLATED_TEMPLATE_DIRS & set(path.relative_to(ROOT).parts[:-1]):
            continue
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


def test_po_entries_are_translated_with_their_placeholders() -> None:
    """Every .po entry has an English translation, none is fuzzy, placeholders are kept."""
    placeholder = re.compile(r"%\((\w+)\)s")

    assert ENTRIES
    assert [entry.msgid for entry in ENTRIES if not all(entry.msgstrs)] == []
    assert [entry.msgid for entry in ENTRIES if entry.fuzzy] == []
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
    assert sorted(_po_msgids() - _template_msgids() - _python_msgids()) == []
