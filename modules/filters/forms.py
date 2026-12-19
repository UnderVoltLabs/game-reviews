from typing import Any

from django import forms
from django.core.exceptions import ImproperlyConfigured
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from modules.games import services as games_services
from modules.reviews import services as reviews_services

SORT_LABELS = {
    "recent": _("Plus récentes"),
    "score_desc": _("Meilleures notes"),
    "score_asc": _("Moins bonnes notes"),
}
_unlabelled = set(reviews_services.SORT_KEYS) - set(SORT_LABELS)
if _unlabelled:
    raise ImproperlyConfigured(f"Sort keys without a French label: {sorted(_unlabelled)}")
SORT_CHOICES = [(key, SORT_LABELS[key]) for key in reviews_services.SORT_KEYS]


class FilterForm(forms.Form):
    """Validates the review filters: platform, score range and sort order."""

    plateforme = forms.ChoiceField(label=_("Plateforme"), required=False)
    note_min = forms.IntegerField(
        label=_("Note minimale"), required=False, min_value=0, max_value=10
    )
    note_max = forms.IntegerField(
        label=_("Note maximale"), required=False, min_value=0, max_value=10
    )
    tri = forms.ChoiceField(label=_("Trier par"), required=False, choices=SORT_CHOICES)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Fill the platform choices from the games module."""
        super().__init__(*args, **kwargs)
        field = self.fields["plateforme"]
        assert isinstance(field, forms.ChoiceField)
        platforms = games_services.list_platforms()
        field.choices = [("", gettext("Toutes")), *((p, p) for p in platforms)]

    def clean(self) -> dict[str, Any]:
        """Check that the minimum score does not exceed the maximum."""
        cleaned: dict[str, Any] = super().clean() or {}
        low, high = cleaned.get("note_min"), cleaned.get("note_max")
        if low is not None and high is not None and low > high:
            raise forms.ValidationError(
                gettext("La note minimale ne peut pas dépasser la note maximale.")
            )
        return cleaned
