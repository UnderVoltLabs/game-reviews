from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render

from modules.stats import services


def summary(request: HttpRequest) -> HttpResponse:
    """Render the stats fragment loaded by HTMX on the home page."""
    return render(request, "stats/_summary.html", {"stats": services.summary()})


def index(request: HttpRequest) -> HttpResponse:
    """Render the stats page: key figures, criteria, score distribution and platforms."""
    return render(request, "stats/index.html", {"stats": services.overview()})


def platforms(request: HttpRequest) -> HttpResponse:
    """Send the old platforms page to the stats page, which now holds the platforms."""
    return redirect("stats:index", permanent=True)
