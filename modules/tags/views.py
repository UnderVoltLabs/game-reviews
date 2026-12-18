from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render

from modules.tags import services


def tag_list(request: HttpRequest) -> HttpResponse:
    """Render the list of genres."""
    return render(request, "tags/index.html", {"tags": services.list_tags()})


def tag_detail(request: HttpRequest, slug: str) -> HttpResponse:
    """Render one genre with its games, or 404."""
    try:
        tag = services.tag_detail(slug=slug)
    except services.TagNotFoundError as exc:
        raise Http404("Genre introuvable") from exc
    return render(request, "tags/detail.html", {"tag": tag, "games": tag.games})
