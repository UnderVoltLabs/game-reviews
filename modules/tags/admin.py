from django.contrib import admin

from modules.tags.models import Tag


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin[Tag]):
    """Admin for genres."""

    prepopulated_fields = {"slug": ("name",)}
    filter_horizontal = ("games",)
    search_fields = ["name"]
