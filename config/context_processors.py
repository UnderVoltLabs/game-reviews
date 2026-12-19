"""Template context shared by every page."""

from dataclasses import dataclass
from urllib.parse import urlsplit

from django.conf import settings
from django.http import HttpRequest
from django.urls import reverse, translate_url
from django.utils.translation import get_language


@dataclass(frozen=True, slots=True)
class LanguageLink:
    """The current page in one site language, for the switcher and hreflang links."""

    code: str
    name: str
    url: str
    absolute_url: str
    current: bool


def language_links(request: HttpRequest) -> dict[str, list[LanguageLink]]:
    """Return the current page's URL in each site language."""
    path = request.get_full_path()
    # Browsers read //host/ (any number of leading slashes) as another site: never link off-site.
    if path.startswith("//") or urlsplit(path).netloc:
        path = reverse("reviews:home")
    active = get_language()
    return {
        "language_links": [
            LanguageLink(
                code=code,
                name=name,
                url=url,
                absolute_url=request.build_absolute_uri(url),
                current=code == active,
            )
            for code, name in settings.LANGUAGES
            for url in [translate_url(path, code)]
        ]
    }
