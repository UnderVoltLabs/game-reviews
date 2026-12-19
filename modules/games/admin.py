from django.contrib import admin
from django.http import HttpRequest

from modules.games.models import Game, GameMedia


class GameMediaInline(admin.TabularInline[GameMedia, Game]):
    """Read-only list of a game's imported media."""

    model = GameMedia
    extra = 0
    fields = ["kind", "file", "position"]
    readonly_fields = ["kind", "file", "position"]

    def has_add_permission(self, request: HttpRequest, obj: Game | None = None) -> bool:
        """Media come from ScreenScraper imports only."""
        return False

    def has_change_permission(self, request: HttpRequest, obj: Game | None = None) -> bool:
        """Media are read-only."""
        return False


@admin.register(Game)
class GameAdmin(admin.ModelAdmin[Game]):
    list_display = ["title", "platform", "release_date"]
    list_filter = ["platform"]
    search_fields = ["title", "platform", "publisher", "developer"]
    inlines = [GameMediaInline]
    fieldsets = [
        (None, {"fields": ["title", "platform", "image"]}),
        (
            "Métadonnées",
            {
                "fields": [
                    "release_date",
                    "publisher",
                    "developer",
                    "players",
                    "synopsis",
                    "synopsis_en",
                    "community_rating",
                    "screenscraper_id",
                ]
            },
        ),
    ]
