from decimal import Decimal
from typing import Any

from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError
from django.db.models import QuerySet
from django.forms.models import BaseInlineFormSet
from django.http import HttpRequest

from modules.reviews import services
from modules.reviews.models import Criterion, CriterionScore, Review


@admin.register(Criterion)
class CriterionAdmin(admin.ModelAdmin[Criterion]):
    list_display = ["name", "name_en", "slug", "position", "weight"]
    list_editable = ["name_en", "position", "weight"]
    prepopulated_fields = {"slug": ["name"]}

    def save_model(self, request: HttpRequest, obj: Criterion, form: Any, change: bool) -> None:
        """Save the criterion; a new weight recomputes every review's score."""
        super().save_model(request, obj, form, change)
        if change and "weight" in form.changed_data:
            services.recompute_all_scores()


class CriterionScoreFormSet(BaseInlineFormSet):
    """Inline formset that requires at least one scored criterion."""

    def clean(self) -> None:
        """Reject a review whose criteria are all left blank (not applicable)."""
        super().clean()
        scored = [
            form
            for form in self.forms
            if form.cleaned_data
            and not form.cleaned_data.get("DELETE")
            and form.cleaned_data.get("score") is not None
        ]
        if not scored:
            raise ValidationError("Au moins un critère doit être noté.")


class CriterionScoreInline(admin.TabularInline[CriterionScore, Review]):
    model = CriterionScore
    formset = CriterionScoreFormSet
    can_delete = False

    def get_queryset(self, request: HttpRequest) -> QuerySet[CriterionScore]:
        """Fetch each row's criterion with it, for the row labels."""
        return super().get_queryset(request).select_related("criterion")

    def missing_criteria(self, obj: Review | None) -> list[Criterion]:
        """Return the criteria this review has no row for yet, in display order."""
        criteria = Criterion.objects.all()
        if obj is not None and obj.pk is not None:
            criteria = criteria.exclude(scores__review=obj)
        return list(criteria)

    def get_extra(self, request: HttpRequest, obj: Review | None = None, **kwargs: Any) -> int:
        """Show one extra row per criterion not yet scored."""
        return len(self.missing_criteria(obj))

    def get_max_num(self, request: HttpRequest, obj: Review | None = None, **kwargs: Any) -> int:
        """Allow at most one row per criterion."""
        return Criterion.objects.count()

    def formfield_for_foreignkey(
        self, db_field: Any, request: HttpRequest, **kwargs: Any
    ) -> forms.ModelChoiceField | None:
        """Lock the criterion column: each row is prefilled with its criterion."""
        field = super().formfield_for_foreignkey(db_field, request, **kwargs)
        if db_field.name == "criterion" and field is not None:
            field.disabled = True
        return field


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin[Review]):
    list_display = ["game", "score", "published_on"]
    list_filter = ["published_on"]
    search_fields = ["game__title"]
    autocomplete_fields = ["game"]
    date_hierarchy = "published_on"
    readonly_fields = ["score"]
    inlines = [CriterionScoreInline]

    def get_changeform_initial_data(self, request: HttpRequest) -> dict[str, Any]:
        """Return the initial form data, dropping a `game` value that is not a positive integer."""
        initial: dict[str, Any] = super().get_changeform_initial_data(request)
        game = initial.get("game")
        if game is not None and not (str(game).isascii() and str(game).isdigit() and int(game) > 0):
            del initial["game"]
        return initial

    def get_formset_kwargs(
        self, request: HttpRequest, obj: Review, inline: Any, prefix: str
    ) -> dict[str, Any]:
        """Prefill the extra criterion rows, one per criterion the review lacks."""
        kwargs: dict[str, Any] = super().get_formset_kwargs(request, obj, inline, prefix)
        if isinstance(inline, CriterionScoreInline):
            kwargs["initial"] = [
                {"criterion": criterion.pk} for criterion in inline.missing_criteria(obj)
            ]
        return kwargs

    def save_model(self, request: HttpRequest, obj: Review, form: Any, change: bool) -> None:
        """Save the review with a placeholder score on creation; save_related computes it."""
        # The admin change view runs in one transaction, so the placeholder is never visible.
        if obj.score is None:
            obj.score = Decimal(0)
        super().save_model(request, obj, form, change)

    def save_related(self, request: HttpRequest, form: Any, formsets: Any, change: bool) -> None:
        """Save the criterion scores, then recompute the review's score from them."""
        super().save_related(request, form, formsets, change)
        services.recompute_score(review_id=form.instance.pk)
