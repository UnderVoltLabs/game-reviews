from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render

from modules.reviews import services as reviews_services
from modules.tags.services import TagNotFoundError


def tag_list(request: HttpRequest) -> HttpResponse:
    """Render the genres, each with its covers and the average of its reviews."""
    return render(request, "tags/index.html", {"genres": reviews_services.genre_cards()})


def tag_detail(request: HttpRequest, slug: str) -> HttpResponse:
    """Render one genre: its reviewed games as cards, then the untested ones; or 404."""
    try:
        page = reviews_services.genre_page(slug=slug)
    except TagNotFoundError as exc:
        raise Http404("Genre introuvable") from exc
    return render(request, "tags/detail.html", {"genre": page})
