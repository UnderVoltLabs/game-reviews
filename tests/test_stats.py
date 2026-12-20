import itertools
import re
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest
from django.test import Client
from pytest_django import Settings

from modules.games import services as games_services
from modules.games.services import GameMetadata, MediaFile
from modules.reviews import services as reviews_services
from modules.stats import services as stats_services

INDEX_URL = "/stats/"
SUMMARY_URL = "/stats/resume/"
PLATFORMS_URL = "/stats/plateformes/"
EVIL = "</script><script>alert(1)</script>"
ESCAPED_EVIL = "&lt;/script&gt;&lt;script&gt;alert(1)&lt;/script&gt;"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
_SCREENSCRAPER_IDS = itertools.count(5000)


def _reviews(title: str, platform: str, scores: list[int]) -> int:
    """Create a game and one review per score; return the game id."""
    game = games_services.create_game(title=title, platform=platform)
    for score in scores:
        reviews_services.create_review(
            game_id=game.pk, scores={"jouabilite": score}, published_on=date(2026, 12, 1)
        )
    return game.pk


@pytest.fixture
def media_dir(settings: Settings, tmp_path: Path) -> Path:
    """Point MEDIA_ROOT at a temporary directory; return the directory of the source files."""
    settings.MEDIA_ROOT = tmp_path / "media"
    source = tmp_path / "source"
    source.mkdir()
    return source


def _imaged_game(source: Path, *, title: str, kinds: tuple[str, ...]) -> int:
    """Create a game with one PNG per media kind (box_2d is the cover); return its id."""
    media = []
    for kind in kinds:
        path = source / f"{uuid4().hex}.src"
        path.write_bytes(PNG)
        media.append(MediaFile(kind=kind, path=path, extension="png"))
    saved = games_services.save_game_metadata(
        metadata=GameMetadata(
            screenscraper_id=next(_SCREENSCRAPER_IDS),
            screenscraper_system_id=None,
            title=title,
            platform="PC",
            release_date=None,
            publisher="",
            developer="",
            players="",
            synopsis="",
            community_rating=None,
        ),
        media=media,
    )
    return saved.game_id


def _section(html: str, start: str, end: str | None = None) -> str:
    """Return the part of the page between two texts (to the end when end is None)."""
    after = html.split(start, 1)[1]
    return after.split(end, 1)[0] if end is not None else after


# services: summary (home chip fragment)


@pytest.mark.django_db
def test_stats_summary_marks(client: Client) -> None:
    """The stats fragment gives the count and the French-formatted average as two marks."""
    game = games_services.create_game(title="Neon Drift", platform="PC")
    for score in (7, 8):
        reviews_services.create_review(
            game_id=game.pk, scores={"jouabilite": score}, published_on=date(2026, 12, 1)
        )

    html = client.get(SUMMARY_URL).content.decode()

    assert "<span>2 reviews</span>" in html
    assert "<span>Note moyenne 7,5 sur 10</span>" in html


@pytest.mark.django_db
def test_stats_summary_without_reviews(client: Client) -> None:
    """With no review, the fragment is empty: the home page's empty state already says it."""
    response = client.get(SUMMARY_URL)

    assert response.status_code == 200
    assert response.content.decode().strip() == ""


@pytest.mark.django_db
def test_stats_summary_is_a_fragment_for_htmx(client: Client) -> None:
    """The home chip fragment loaded by HTMX has no page layout around it."""
    _reviews("Neon Drift", "PC", [7])

    response = client.get(SUMMARY_URL, HTTP_HX_REQUEST="true")
    html = response.content.decode()

    assert response.status_code == 200
    assert [t.name for t in response.templates] == ["stats/_summary.html"]
    assert "<html" not in html
    assert "<span>1 review</span>" in html


# services: platform_averages


@pytest.mark.django_db
def test_platform_averages_rounds_to_one_decimal() -> None:
    """Scores 7, 8 and 8 average 7.7, and the count is kept."""
    _reviews("Neon Drift", "PC", [7, 8, 8])

    [row] = stats_services.platform_averages()

    assert row.platform == "PC"
    assert row.average_score == 7.7
    assert row.review_count == 3


@pytest.mark.django_db
def test_platform_averages_round_half_up() -> None:
    """7, 7, 7 and 8 average 7.25 -> 7.3; reviews of 7.3 and 7.4 average 7.35 -> 7.4."""
    _reviews("A", "PC", [7, 7, 7, 8])
    game = games_services.create_game(title="B", platform="Switch").pk
    # (9 + 7 + 6) / 3 = 7.33 -> 7.3; (8 * 3 + 7 + 6) / 5 = 7.4 (Jouabilité weighs 3).
    reviews_services.create_review(
        game_id=game, scores={"graphismes": 9, "animation": 7, "bande-son": 6}
    )
    reviews_services.create_review(
        game_id=game, scores={"jouabilite": 8, "graphismes": 7, "animation": 6}
    )

    rows = {row.platform: row.average_score for row in stats_services.platform_averages()}

    assert rows == {"PC": 7.3, "Switch": 7.4}


@pytest.mark.django_db
def test_platform_averages_sorted_best_first() -> None:
    """Several platforms come out best average first."""
    _reviews("A", "Switch", [4])
    _reviews("B", "PC", [6])
    _reviews("C", "PS5", [9])

    rows = stats_services.platform_averages()

    assert [row.platform for row in rows] == ["PS5", "PC", "Switch"]
    assert [row.average_score for row in rows] == [9, 6, 4]


@pytest.mark.django_db
def test_platform_averages_ties_sorted_by_platform_name_case_insensitive() -> None:
    """Platforms with the same average are sorted by name, whatever the case."""
    _reviews("A", "Switch", [7])
    _reviews("B", "pc", [7])
    _reviews("C", "Amiga", [7])
    _reviews("D", "Megadrive", [9])

    rows = stats_services.platform_averages()

    assert [row.platform for row in rows] == ["Megadrive", "Amiga", "pc", "Switch"]


@pytest.mark.django_db
def test_platform_averages_empty() -> None:
    """With no review, there is no average."""
    assert stats_services.platform_averages() == []


# services: overview


@pytest.mark.django_db
def test_overview_without_reviews() -> None:
    """With no review, the overview is empty but complete: 11 empty buckets, no extremes."""
    overview = stats_services.overview()

    assert overview.summary == stats_services.StatsSummary(review_count=0, average_score=None)
    assert overview.best is None
    assert overview.worst is None
    assert [c.average for c in overview.criteria] == [None] * 6
    assert [(b.score, b.count) for b in overview.distribution] == [(p, 0) for p in range(11)]
    assert overview.distribution_peak == 0
    assert overview.platforms == []


@pytest.mark.django_db
def test_overview_gathers_every_block() -> None:
    """The overview holds the summary, extremes, criteria, distribution, its peak and platforms."""
    best = _reviews("Best", "PS5", [9])
    worst = _reviews("Worst", "Switch", [4])
    _reviews("Middle", "PC", [7, 7])

    overview = stats_services.overview()

    assert overview.summary.review_count == 4
    assert overview.summary.average_score == 6.75
    assert overview.best is not None and overview.best.game_id == best
    assert overview.worst is not None and overview.worst.game_id == worst
    assert overview.criteria == reviews_services.criterion_averages()
    assert overview.distribution == reviews_services.score_distribution()
    assert overview.distribution_peak == 2
    assert overview.platforms == stats_services.platform_averages()
    assert [p.platform for p in overview.platforms] == ["PS5", "PC", "Switch"]


# views: stats page


@pytest.mark.django_db
def test_stats_page_renders_the_overview(client: Client) -> None:
    """The stats page renders stats/index.html with the overview as `stats`."""
    _reviews("Neon Drift", "PC", [7])

    response = client.get(INDEX_URL)

    assert response.status_code == 200
    assert "stats/index.html" in [t.name for t in response.templates]
    assert response.context["stats"] == stats_services.overview()
    assert "<title>Stats · Undervolt Review</title>" in response.content.decode()


@pytest.mark.django_db
def test_stats_page_without_reviews(client: Client) -> None:
    """With no review, the page is a 200 with its empty state and none of the blocks."""
    response = client.get(INDEX_URL)
    html = response.content.decode()

    assert response.status_code == 200
    assert "Banc de mesure" in html
    assert "Pas encore de review à mesurer." in html
    for absent in (
        "stats-readouts",
        "stats-histogram",
        "stats-platforms",
        "Meilleure note",
        "Note la plus basse",
        "Moyenne par critère",
        "Répartition des notes",
        "score-disc",
    ):
        assert absent not in html, absent


@pytest.mark.django_db
def test_stats_page_key_figures(client: Client, media_dir: Path) -> None:
    """The key figures show the count, the average disc and the best and worst games."""
    best = _imaged_game(media_dir, title="Neon Drift", kinds=("box_2d", "box_3d"))
    worst = _imaged_game(media_dir, title="Rust Bucket", kinds=("box_2d",))
    middle = games_services.create_game(title="Grey Zone", platform="PC").pk
    for game_id, score in ((best, 9), (worst, 4), (middle, 7)):
        reviews_services.create_review(game_id=game_id, scores={"jouabilite": score})
    covers = games_services.get_game_summaries([best, worst])

    html = client.get(INDEX_URL).content.decode()

    figures = _section(html, "Chiffres clés", "Moyenne par critère")
    assert ">3</p>" in figures
    assert 'aria-label="Note : 6,7 sur 10"' in figures
    best_block = _section(figures, "Meilleure note", "Note la plus basse")
    worst_block = _section(figures, "Note la plus basse")
    assert f'href="/jeux/{best}/"' in best_block
    assert ">Neon Drift</a>" in best_block
    assert 'aria-label="Note : 9 sur 10"' in best_block
    assert f'src="{covers[best].box_3d_url}"' in best_block
    assert 'alt="Jaquette de Neon Drift"' in best_block
    assert f'href="/jeux/{worst}/"' in worst_block
    assert ">Rust Bucket</a>" in worst_block
    assert 'aria-label="Note : 4 sur 10"' in worst_block
    assert f'src="{covers[worst].image_url}"' in worst_block
    assert "Grey Zone" not in figures


@pytest.mark.django_db
def test_stats_page_average_disc_passes_an_unlocalized_score(client: Client) -> None:
    """The average disc gets a dot-decimal --score for CSS and a comma-decimal label."""
    _reviews("Neon Drift", "PC", [7, 8])

    html = client.get(INDEX_URL).content.decode()

    figures = _section(html, "Chiffres clés", "Moyenne par critère")
    assert 'style="--score: 7.5"' in figures
    assert "7,5</div>" in figures


@pytest.mark.django_db
def test_stats_page_single_review_has_no_worst(client: Client) -> None:
    """With a single review, only the best game is shown."""
    game_id = _reviews("Neon Drift", "PC", [8])

    html = client.get(INDEX_URL).content.decode()

    assert "Meilleure note" in html
    assert "Note la plus basse" not in html
    assert html.count(f'href="/jeux/{game_id}/"') == 1


@pytest.mark.django_db
def test_stats_page_all_tied_reviews_have_no_worst(client: Client) -> None:
    """When every review has the same score, only the more recent one shows, as the best."""
    older = games_services.create_game(title="Older", platform="PC").pk
    newer = games_services.create_game(title="Newer", platform="PC").pk
    reviews_services.create_review(
        game_id=older, scores={"jouabilite": 8}, published_on=date(2026, 1, 1)
    )
    reviews_services.create_review(
        game_id=newer, scores={"jouabilite": 8}, published_on=date(2026, 6, 1)
    )

    html = client.get(INDEX_URL).content.decode()

    figures = _section(html, "Chiffres clés", "Moyenne par critère")
    assert "Meilleure note" in figures
    assert "Note la plus basse" not in figures
    assert f'href="/jeux/{newer}/"' in figures
    assert f'href="/jeux/{older}/"' not in figures


@pytest.mark.django_db
def test_stats_page_shows_half_up_averages(client: Client) -> None:
    """A criterion and a platform averaging 7.25 both read 7,3 on the page."""
    game = games_services.create_game(title="A", platform="PC").pk
    for score in (7, 7, 7, 8):
        reviews_services.create_review(game_id=game, scores={"jouabilite": score})

    html = client.get(INDEX_URL).content.decode()

    criteria = _section(html, "Moyenne par critère", "Répartition des notes")
    table = _section(html, "Note moyenne par plateforme")
    assert "7,3" in criteria
    assert 'style="--score: 7.3"' in criteria
    assert "7,3" in table
    assert "7,2" not in criteria + table


@pytest.mark.django_db
def test_stats_page_criterion_averages(client: Client) -> None:
    """Each criterion shows its average in order; a never scored one says 'Jamais noté'."""
    first = games_services.create_game(title="A", platform="PC").pk
    second = games_services.create_game(title="B", platform="PC").pk
    reviews_services.create_review(
        game_id=first, scores={"graphismes": 8, "jouabilite": 6, "duree-de-vie": None}
    )
    reviews_services.create_review(game_id=second, scores={"graphismes": 7, "jouabilite": 7})

    html = client.get(INDEX_URL).content.decode()

    criteria = _section(html, "Moyenne par critère", "Répartition des notes")
    positions = [
        criteria.index(text)
        for text in ("Graphismes", "7,5", "Animation", "Jouabilité", "6,5", "Durée de vie")
    ]
    assert positions == sorted(positions)
    assert 'style="--score: 7.5"' in criteria
    assert 'style="--score: 6.5"' in criteria
    assert criteria.count("criterion-gauge") == 2
    assert criteria.count("Jamais noté") == 4
    assert ">×3</span>" in criteria
    assert ", coefficient 3" in criteria
    assert ">×2</span>" in criteria
    assert "×1" not in criteria


@pytest.mark.django_db
def test_stats_page_distribution(client: Client) -> None:
    """The histogram has 11 bars with a share relative to the peak and a spoken sentence each."""
    game = games_services.create_game(title="A", platform="PC").pk
    # 22 / 3 = 7.33, rounded to 7.3: counted with the 7s.
    reviews_services.create_review(
        game_id=game, scores={"graphismes": 9, "animation": 7, "bande-son": 6}
    )
    for score in (7, 10, 0):
        reviews_services.create_review(game_id=game, scores={"jouabilite": score})

    html = client.get(INDEX_URL).content.decode()

    histogram = _section(html, "Répartition des notes", "Note moyenne par plateforme")
    shares = [int(share) for share in re.findall(r'<li\b[^>]*style="--share: (\d+)"', histogram)]
    assert shares == [50, 0, 0, 0, 0, 0, 0, 100, 0, 0, 50]
    assert histogram.count("stats-histogram-empty") == 8
    assert "2 reviews notées 7" in histogram
    assert "1 review notée 10" in histogram
    assert "1 review notée 0" in histogram


@pytest.mark.django_db
def test_stats_page_distribution_share_rounds(client: Client) -> None:
    """With a peak of 3, a bucket of 1 is 33 % and a bucket of 2 is 67 %."""
    _reviews("A", "PC", [5, 5, 5, 6, 6, 8])

    html = client.get(INDEX_URL).content.decode()

    histogram = _section(html, "Répartition des notes", "Note moyenne par plateforme")
    shares = [int(share) for share in re.findall(r'<li\b[^>]*style="--share: (\d+)"', histogram)]
    assert shares == [0, 0, 0, 0, 0, 100, 67, 0, 33, 0, 0]


@pytest.mark.django_db
def test_stats_page_platform_rows_best_first(client: Client) -> None:
    """The platform table lists every platform best first with its average and review count."""
    _reviews("A", "Switch", [4])
    _reviews("B", "PC", [7, 8, 8])
    _reviews("C", "PS5", [9])

    html = client.get(INDEX_URL).content.decode()

    table = _section(html, "Note moyenne par plateforme")
    rows = re.findall(r'<th scope="row">([^<]*)</th>', table)
    assert rows == ["PS5", "PC", "Switch"]
    assert "9,0" in table
    assert "7,7" in table
    assert "4,0" in table
    assert 'style="--score: 7.7"' in table
    assert '<span class="sr-only"> sur 10</span>' in table
    assert ">3</td>" in table


@pytest.mark.django_db
def test_stats_page_escapes_titles_and_platforms(client: Client) -> None:
    """A hostile title and platform stay escaped in the extremes and the platform table."""
    _reviews(EVIL, EVIL, [8])
    _reviews("Other", "PC", [3])

    html = client.get(INDEX_URL).content.decode()

    assert "<script>alert(1)" not in html
    assert "</script><script>" not in html
    assert html.count(ESCAPED_EVIL) >= 3


@pytest.mark.django_db
def test_stats_page_has_no_chart_script(client: Client) -> None:
    """Chart.js is gone: no canvas, no JSON block, only local scripts that are not the chart."""
    _reviews("A", "PC", [7])
    _reviews("B", "Switch", [4])

    html = client.get(INDEX_URL).content.decode()

    assert "<canvas" not in html
    assert "chart.umd" not in html
    assert "platform_chart" not in html
    assert 'id="platform-scores"' not in html
    assert 'type="application/json"' not in html
    sources = re.findall(r'<script[^>]*\ssrc="([^"]+)"', html)
    assert all(source.startswith("/static/") for source in sources)
    assert not any("/static/stats/" in source for source in sources)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("path", "target"),
    [(PLATFORMS_URL, "/stats/"), ("/en/stats/platforms/", "/en/stats/")],
)
def test_platforms_url_redirects_permanently_to_the_stats_page(
    client: Client, path: str, target: str
) -> None:
    """The old platforms page is a 301 to the stats page in the same language."""
    _reviews("A", "PC", [7])

    response = client.get(path)

    assert response.status_code == 301
    assert response["Location"] == target
    assert client.get(target).status_code == 200


@pytest.mark.django_db
def test_stats_tab_is_current_on_the_stats_page_only(client: Client) -> None:
    """The Stats tab links to /stats/ and carries aria-current there, not on the home page."""
    stats_link = '<a href="/stats/" class="tab" aria-current="page">Stats</a>'

    assert stats_link in client.get(INDEX_URL).content.decode()
    home = client.get("/").content.decode()
    assert stats_link not in home
    assert '<a href="/stats/" class="tab">Stats</a>' in home
