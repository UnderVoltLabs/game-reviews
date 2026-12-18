from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET
from django.views.decorators.vary import vary_on_headers
from django_htmx.middleware import HtmxDetails

from modules.filters import services


class HtmxRequest(HttpRequest):
    """HttpRequest as seen after the django-htmx middleware."""

    htmx: HtmxDetails


@require_GET
@vary_on_headers("HX-Request")
def results(request: HtmxRequest) -> HttpResponse:
    """Render the filtered reviews: a fragment for HTMX, the full page otherwise."""
    found = services.search(request.GET)
    template = "filters/_results.html" if request.htmx else "filters/index.html"
    return render(
        request,
        template,
        {"form": found.form, "cards": found.cards, "max_results": services.MAX_RESULTS},
    )


@require_GET
def form(request: HttpRequest) -> HttpResponse:
    """Render the unbound filter form fragment, loaded by HTMX on the home page."""
    return render(request, "filters/_form.html", {"form": services.empty_form()})
