from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from modules.stats import services


def summary(request: HttpRequest) -> HttpResponse:
    """Render the stats fragment loaded by HTMX on the home page."""
    return render(request, "stats/_summary.html", {"stats": services.summary()})
