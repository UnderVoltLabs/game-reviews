from django.contrib import admin

from modules.games.models import Game


@admin.register(Game)
class GameAdmin(admin.ModelAdmin[Game]):
    list_display = ["title", "platform"]
    list_filter = ["platform"]
    search_fields = ["title", "platform"]
