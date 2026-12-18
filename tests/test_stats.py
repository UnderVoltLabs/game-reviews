import json
import re
from datetime import date

import pytest
from django.test import Client

from modules.games import services as games_services
from modules.reviews import services as reviews_services
from modules.stats import services as stats_services

PLATFORMS_URL = "/stats/plateformes/"
EVIL_PLATFORM = "</script><script>alert(1)</script>"


def _reviews(title: str, platform: str, scores: list[int]) -> None:
    """Create a game and one review per score."""
    game = games_services.create_game(title=title, platform=platform)
    for score in scores:
        reviews_services.create_review(
            game_id=game.pk, scores={"jouabilite": score}, published_on=date(2026, 12, 1)
        )


def _json_block(html: str) -> list[dict[str, object]]:
    """Parse the platform-scores json_script block of a page."""
    match = re.search(
        r'<script id="platform-scores" type="application/json">(.*?)</script>', html, re.S
    )
    assert match is not None
    parsed: list[dict[str, object]] = json.loads(match.group(1))
    return parsed


@pytest.mark.django_db
def test_stats_summary_marks(client: Client) -> None:
    """The stats fragment gives the count and the French-formatted average as two marks."""
    game = games_services.create_game(title="Neon Drift", platform="PC")
    for score in (7, 8):
        reviews_services.create_review(
            game_id=game.pk, scores={"jouabilite": score}, published_on=date(2026, 12, 1)
        )

    html = client.get("/stats/").content.decode()

    assert "<span>2 reviews</span>" in html
    assert "<span>Note moyenne 7,5 sur 10</span>" in html


@pytest.mark.django_db
def test_stats_summary_without_reviews(client: Client) -> None:
    """With no review, the fragment is empty: the home page's empty state already says it."""
    response = client.get("/stats/")

    assert response.status_code == 200
    assert response.content.decode().strip() == ""


@pytest.mark.django_db
def test_platform_averages_rounds_to_one_decimal() -> None:
    """Scores 7, 8 and 8 average 7.7, and the count is kept."""
    _reviews("Neon Drift", "PC", [7, 8, 8])

    [row] = stats_services.platform_averages()

    assert row.platform == "PC"
    assert row.average_score == 7.7
    assert row.review_count == 3


@pytest.mark.django_db
def test_platform_averages_sorted_by_platform() -> None:
    """Several platforms come out in sorted order."""
    _reviews("A", "Switch", [4])
    _reviews("B", "PC", [6])
    _reviews("C", "PS5", [9])

    rows = stats_services.platform_averages()

    assert [row.platform for row in rows] == ["PC", "PS5", "Switch"]
    assert [row.average_score for row in rows] == [6, 9, 4]


@pytest.mark.django_db
def test_platform_averages_empty() -> None:
    """With no review, there is no average."""
    assert stats_services.platform_averages() == []


@pytest.mark.django_db
def test_platforms_page_without_reviews(client: Client) -> None:
    """With no review, the page is a 200 with its empty state and no chart."""
    response = client.get(PLATFORMS_URL)
    html = response.content.decode()

    assert response.status_code == 200
    assert "Pas encore de review à mesurer." in html
    assert 'id="platform-scores"' not in html
    assert 'id="platform-chart"' not in html


@pytest.mark.django_db
def test_platforms_page_json_matches_averages(client: Client) -> None:
    """The json_script block parses to the averages of each platform."""
    _reviews("A", "PC", [7, 8, 8])
    _reviews("B", "Switch", [4])

    html = client.get(PLATFORMS_URL).content.decode()

    assert _json_block(html) == [
        {"platform": "PC", "average": 7.7, "count": 3},
        {"platform": "Switch", "average": 4, "count": 1},
    ]


@pytest.mark.django_db
def test_platforms_page_has_canvas_and_table_rows(client: Client) -> None:
    """The page has the chart canvas and one table row per platform."""
    _reviews("A", "PC", [7, 8, 8])
    _reviews("B", "Switch", [4])

    html = client.get(PLATFORMS_URL).content.decode()

    assert "<canvas" in html
    assert 'id="platform-chart"' in html
    assert "<table" in html
    assert '<th scope="row">PC</th>' in html
    assert '<th scope="row">Switch</th>' in html
    assert "7,7 sur 10" in html
    assert "4,0 sur 10" in html


@pytest.mark.django_db
def test_platforms_page_loads_local_scripts_only(client: Client) -> None:
    """Chart.js and the chart script come from /static/, never from a CDN."""
    _reviews("A", "PC", [7])

    html = client.get(PLATFORMS_URL).content.decode()

    assert "/static/stats/vendor/chart.umd.min.js" in html
    assert "/static/stats/platform_chart.js" in html
    sources = re.findall(r'<script[^>]*\ssrc="([^"]+)"', html)
    assert sources
    assert all(source.startswith("/static/") for source in sources)
    assert "cdn.jsdelivr" not in html
    assert "unpkg.com" not in html


@pytest.mark.django_db
def test_platforms_page_escapes_platform_name(client: Client) -> None:
    """A hostile platform name stays escaped in the json_script block and the table."""
    _reviews("A", EVIL_PLATFORM, [7])

    html = client.get(PLATFORMS_URL).content.decode()

    assert "</script><script>alert(1)" not in html
    assert "<script>alert(1)" not in html
    assert "\\u003C/script\\u003E" in html
    assert "&lt;/script&gt;&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert _json_block(html)[0]["platform"] == EVIL_PLATFORM


@pytest.mark.django_db
def test_stats_tab_is_current_on_platforms_page_only(client: Client) -> None:
    """The Stats tab carries aria-current on the stats page, not on the home page."""
    stats_link = '<a href="/stats/plateformes/" class="tab" aria-current="page">Stats</a>'

    assert stats_link in client.get(PLATFORMS_URL).content.decode()
    assert stats_link not in client.get("/").content.decode()
    assert 'href="/stats/plateformes/" class="tab">Stats</a>' in client.get("/").content.decode()
