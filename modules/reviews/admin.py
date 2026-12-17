from django.contrib import admin

from modules.reviews.models import Review


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin[Review]):
    list_display = ["game", "score", "published_on"]
    list_filter = ["score", "published_on"]
    search_fields = ["game__title", "body"]
    autocomplete_fields = ["game"]
    date_hierarchy = "published_on"
