"""Pick the pictogram of a genre from keywords in its slug (genres are free text)."""

from django import template

register = template.Library()

# Most specific first: "plateforme-shooter-scrolling" is a shooter, "action-aventure" an adventure.
GENRE_ICON_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("shooter", ("shoot", "-tir-", "-fps-")),
    ("racing", ("course", "racing", "-race", "pilotage", "driving")),
    ("fighting", ("combat", "fight", "-beat")),
    ("sport", ("-sport",)),
    ("rpg", ("rpg", "-role")),
    ("strategy", ("strateg",)),
    ("puzzle", ("reflex", "puzzle")),
    ("simulation", ("simul",)),
    ("platform", ("platef", "platform")),
    ("adventure", ("venture",)),
    ("action", ("action",)),
    ("compilation", ("compil",)),
)


@register.simple_tag
def genre_icon(slug: str) -> str:
    """Return the icon name for a genre slug, "generic" when no keyword matches."""
    padded = f"-{slug}-"
    for icon, keywords in GENRE_ICON_KEYWORDS:
        if any(keyword in padded for keyword in keywords):
            return icon
    return "generic"
