from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from modules.reviews.models import Review


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin[Review]):
    list_display = ["game", "score", "published_on"]
    list_filter = ["score", "published_on"]
    search_fields = ["game__title", "body"]
    autocomplete_fields = ["game"]
    date_hierarchy = "published_on"

    def get_changeform_initial_data(self, request: HttpRequest) -> dict[str, Any]:
        """Return the initial form data, dropping a `game` value that is not a positive integer."""
        initial: dict[str, Any] = super().get_changeform_initial_data(request)
        game = initial.get("game")
        if game is not None and not (str(game).isascii() and str(game).isdigit() and int(game) > 0):
            del initial["game"]
        return initial
