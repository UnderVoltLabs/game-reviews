"""Language helpers shared by the modules: pick the text of the active language."""

from django.utils.translation import get_language


def is_english() -> bool:
    """Return True when the active language is English."""
    return (get_language() or "").startswith("en")


def fallback_lang(text: str, text_en: str) -> str:
    """Return "fr" when localized() falls back to French text under English, else ""."""
    return "fr" if text and not text_en and is_english() else ""


def localized(text: str, text_en: str) -> str:
    """Return the English text when English is active and it exists, else the French one."""
    return text_en if text_en and is_english() else text
