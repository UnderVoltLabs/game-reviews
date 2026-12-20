import re
from urllib.parse import urlsplit

from django.conf import settings
from django.conf.urls.i18n import i18n_patterns
from django.contrib import admin
from django.urls import URLPattern, URLResolver, include, path, re_path
from django.utils.translation import gettext_lazy as _

from config.media import serve_media

# The admin (two-factor, see modules.accounts) lives at ADMIN_URL, outside i18n_patterns.
urlpatterns: list[URLPattern | URLResolver] = [
    path(f"{settings.ADMIN_URL}screenscraper/", include("modules.catalog.urls")),
    path(settings.ADMIN_URL, admin.site.urls),
]

# The public site, in French without a prefix and in English under /en/ (translated paths).
urlpatterns += i18n_patterns(
    path(_("stats/"), include("modules.stats.urls")),
    path(_("filtres/"), include("modules.filters.urls")),
    path(_("genres/"), include("modules.tags.urls")),
    path("", include("modules.reviews.urls")),
    prefix_default_language=False,
)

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
