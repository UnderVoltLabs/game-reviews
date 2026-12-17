from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from modules.reviews import services


def home(request: HttpRequest) -> HttpResponse:
    """Render the home page with the latest reviews."""
    return render(request, "reviews/index.html", {"cards": services.latest_review_cards()})
