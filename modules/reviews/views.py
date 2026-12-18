from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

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
            "cards": reviews.grid,
        },
    )
