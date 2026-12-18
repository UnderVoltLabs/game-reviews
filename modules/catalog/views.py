"""Admin-only views to search, import and refresh games from ScreenScraper."""

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseForbidden
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from modules.catalog import services
from modules.catalog.client import ScreenScraperError
from modules.catalog.forms import ImportForm, SearchForm
from modules.games import services as games_services


def _require_perm(request: HttpRequest, perm: str) -> None:
    """Raise PermissionDenied unless the user holds the permission."""
    if not request.user.has_perm(perm):
        raise PermissionDenied


def _context(request: HttpRequest, title: str) -> dict[str, object]:
    """Return the base admin template context."""
    return {**admin.site.each_context(request), "title": title}


def _disabled(request: HttpRequest) -> HttpResponse:
    """Render the page explaining how to enable ScreenScraper (503 on non-GET requests)."""
    status = 200 if request.method == "GET" else 503
    return render(
        request, "catalog/admin/disabled.html", _context(request, "ScreenScraper"), status=status
    )


@require_GET
def search(request: HttpRequest) -> HttpResponse:
    """Show the search form and, when a name is given, the matching ScreenScraper games."""
    _require_perm(request, "games.add_game")
    if not services.is_enabled():
        return _disabled(request)
    form = SearchForm(request.GET or None)
    page = None
    try:
        if form.is_bound and form.is_valid():
            page = services.search(
                name=form.cleaned_data["nom"], system_id=form.cleaned_data["systeme"]
            )
        else:
            page = services.search(name=None, system_id=None)
    except ScreenScraperError as exc:
        messages.error(request, exc.message)
    context = {
        **_context(request, "Ajouter un jeu depuis ScreenScraper"),
        "form": form,
        "systems": page.systems if page else [],
        "rows": page.rows if page else [],
        "searched": page.searched if page else False,
        "selected_system": form.data.get("systeme", "") if form.is_bound else "",
    }
    return render(request, "catalog/admin/search.html", context)


@require_GET
def thumbnail(request: HttpRequest, game_id: int, system_id: int) -> HttpResponse:
    """Serve a small re-encoded cover; the remote URL is resolved server-side only."""
    _require_perm(request, "games.add_game")
    if not services.is_enabled():
        raise Http404
    try:
        thumb = services.thumbnail(game_id=game_id, system_id=system_id)
    except ScreenScraperError:
        raise Http404 from None
    if thumb is None:
        raise Http404
    response = HttpResponse(thumb.content, content_type=thumb.content_type)
    response["Cache-Control"] = "private, max-age=86400"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@require_POST
def import_game(request: HttpRequest) -> HttpResponse:
    """Import one game from ScreenScraper, then open the review form with the game preselected."""
    _require_perm(request, "games.add_game")
    if not services.is_enabled():
        return _disabled(request)
    form = ImportForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Requête d'import invalide.")
        return redirect("catalog:search")
    existing = games_services.find_game_by_screenscraper_id(
        screenscraper_id=form.cleaned_data["screenscraper_id"]
    )
    if existing is not None and not request.user.has_perm("games.change_game"):
        return HttpResponseForbidden(
            "Ce jeu existe déjà : sa mise à jour exige la permission de modifier les jeux."
        )
    try:
        game_id = services.import_game(
            screenscraper_id=form.cleaned_data["screenscraper_id"],
            system_id=form.cleaned_data["system_id"],
        )
    except (ScreenScraperError, ValidationError) as exc:
        messages.error(
            request, getattr(exc, "message", None) or "Import impossible : données invalides."
        )
        return redirect("catalog:search")
    messages.success(
        request, "Jeu importé depuis ScreenScraper. Vous pouvez maintenant rédiger la critique."
    )
    return redirect(f"{reverse('admin:reviews_review_add')}?game={game_id}")


@require_POST
def refresh(request: HttpRequest, game_id: int) -> HttpResponse:
    """Refresh a game from ScreenScraper, then return to its admin page."""
    _require_perm(request, "games.change_game")
    if not services.is_enabled():
        return _disabled(request)
    try:
        services.refresh_game(game_id=game_id)
    except games_services.GameNotFoundError:
        raise Http404 from None
    except (ScreenScraperError, ValidationError) as exc:
        messages.error(
            request,
            getattr(exc, "message", None) or "Actualisation impossible : données invalides.",
        )
    else:
        messages.success(request, "Jeu actualisé depuis ScreenScraper.")
    return redirect(reverse("admin:games_game_change", args=[game_id]))
