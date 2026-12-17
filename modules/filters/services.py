"""Public API of the filters module: build the filter form and run the search."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from modules.filters.forms import FilterForm
from modules.reviews import services as reviews_services
from modules.reviews.services import ReviewCard

MAX_RESULTS = 60


@dataclass(frozen=True, slots=True)
class FilterResults:
    """A validated filter form and the review cards it selects."""

    form: FilterForm
    cards: list[ReviewCard]


def empty_form() -> FilterForm:
    """Return an unbound filter form."""
    return FilterForm()


def search(data: Mapping[str, Any]) -> FilterResults:
    """Validate the filters and return matching cards; an invalid form yields no cards."""
    form = FilterForm(data)
    if not form.is_valid():
        return FilterResults(form=form, cards=[])
    cleaned = form.cleaned_data
    cards = reviews_services.filtered_review_cards(
        platform=cleaned["plateforme"] or None,
        min_score=cleaned["note_min"],
        max_score=cleaned["note_max"],
        sort=cleaned["tri"] or "recent",
        limit=MAX_RESULTS,
    )
    return FilterResults(form=form, cards=cards)
