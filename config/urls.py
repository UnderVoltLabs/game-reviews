import re
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib import admin
from django.urls import URLPattern, URLResolver, include, path, re_path

from config.media import serve_media

urlpatterns: list[URLPattern | URLResolver] = [
    path("admin/screenscraper/", include("modules.catalog.urls")),
    path("admin/", admin.site.urls),
    path("stats/", include("modules.stats.urls")),
    path("filtres/", include("modules.filters.urls")),
    path("genres/", include("modules.tags.urls")),
    path("", include("modules.reviews.urls")),
]

# Same guards as django.conf.urls.static.static: never an empty prefix nor another host.
if settings.DEBUG and settings.MEDIA_URL and not urlsplit(settings.MEDIA_URL).netloc:
    # Like django.conf.urls.static.static, but with Range support so videos load and loop.
    urlpatterns += [
        re_path(
            rf"^{re.escape(settings.MEDIA_URL.lstrip('/'))}(?P<path>.*)$",
            serve_media,
            {"document_root": settings.MEDIA_ROOT},
        ),
    ]
