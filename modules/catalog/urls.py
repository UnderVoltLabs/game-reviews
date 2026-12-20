"""URL routes of the catalog module (admin-only, mounted under <ADMIN_URL>screenscraper/)."""

from django.contrib import admin
from django.urls import URLPattern, path

from modules.catalog import views

app_name = "catalog"

urlpatterns: list[URLPattern] = [
    path("", admin.site.admin_view(views.search), name="search"),
    path(
        "vignette/<int:game_id>/<int:system_id>/",
        admin.site.admin_view(views.thumbnail),
        name="thumbnail",
    ),
    path("importer/", admin.site.admin_view(views.import_game), name="import_game"),
    path("actualiser/<int:game_id>/", admin.site.admin_view(views.refresh), name="refresh"),
]
