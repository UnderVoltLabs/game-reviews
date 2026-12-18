from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import URLPattern, URLResolver, include, path

urlpatterns: list[URLPattern | URLResolver] = [
    path("admin/screenscraper/", include("modules.catalog.urls")),
    path("admin/", admin.site.urls),
    path("stats/", include("modules.stats.urls")),
    path("filtres/", include("modules.filters.urls")),
    path("genres/", include("modules.tags.urls")),
    path("", include("modules.reviews.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
