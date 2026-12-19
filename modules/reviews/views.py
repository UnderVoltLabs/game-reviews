from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render

from modules.games.services import GameNotFoundError
from modules.reviews import services

HOME_GRID_SIZE = 9


def home(request: HttpRequest) -> HttpResponse:
    """Render the home page: the chip scene, the featured review, then the latest ones."""
    reviews = services.home_reviews(grid_size=HOME_GRID_SIZE)
    return render(
        request,
        "reviews/index.html",
        {
            "featured": reviews.featured,
            "featured_criteria": reviews.featured_criteria,
            "cards": reviews.grid,
        },
    )


def game(request: HttpRequest, game_id: int) -> HttpResponse:
    """Render the full local page of one game, or 404 when it does not exist."""
    try:
        page = services.game_page(game_id=game_id)
    except GameNotFoundError as error:
        raise Http404("Jeu introuvable") from error
    media = page.detail.media
    return render(
        request,
        "reviews/game.html",
        {
            "page": page,
            "game": page.detail,
            "genres": page.genres,
            "review": page.review,
            "rows": page.rows,
            "extra_images": page.extra_images,
            "media": media,
            "cover_url": page.cover_url,
            "synopsis": page.synopsis,
            "synopsis_lang": page.synopsis_lang,
        },
    )
