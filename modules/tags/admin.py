from django.contrib import admin

from modules.tags.models import Tag


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin[Tag]):
    """Admin for genres."""

    prepopulated_fields = {"slug": ("name",)}
    filter_horizontal = ("games",)
    list_display = ["name", "name_en", "slug"]
    list_editable = ["name_en"]
    search_fields = ["name", "name_en"]
