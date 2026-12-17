from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from modules.stats import services


def summary(request: HttpRequest) -> HttpResponse:
    """Render the stats fragment loaded by HTMX on the home page."""
    return render(request, "stats/_summary.html", {"stats": services.summary()})


def platforms(request: HttpRequest) -> HttpResponse:
    """Render the page charting the average score per platform."""
    averages = services.platform_averages()
    data = [
        {"platform": a.platform, "average": a.average_score, "count": a.review_count}
        for a in averages
    ]
    return render(request, "stats/platforms.html", {"averages": averages, "data": data})
