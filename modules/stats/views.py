from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from modules.stats import services


def summary(request: HttpRequest) -> HttpResponse:
    """Fragment HTML chargé par HTMX sur la page d'accueil."""
    return render(request, "stats/_summary.html", {"stats": services.summary()})
