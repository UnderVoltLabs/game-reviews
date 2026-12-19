from datetime import date

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

MIN_SCORE = 0
MAX_SCORE = 10
MIN_WEIGHT = 1
MAX_WEIGHT = 10


class Criterion(models.Model):
    """One rating criterion, shared by every review (graphics, playability...)."""

    name = models.CharField("nom", max_length=60, unique=True)
    name_en = models.CharField(
        "nom anglais", max_length=60, blank=True, help_text="Pour la version anglaise du site."
    )
    slug = models.SlugField("identifiant", max_length=60, unique=True)
    position = models.PositiveSmallIntegerField("ordre", default=0)
    weight = models.PositiveSmallIntegerField(
        "poids",
        default=1,
        validators=[MinValueValidator(MIN_WEIGHT), MaxValueValidator(MAX_WEIGHT)],
        help_text="Combien de fois ce critère compte dans la note globale.",
    )

    class Meta:
        ordering = ["position", "pk"]
        verbose_name = "critère"
        verbose_name_plural = "critères"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(weight__gte=MIN_WEIGHT, weight__lte=MAX_WEIGHT),
                name="criterion_weight_between_1_and_10",
            ),
        ]

    def __str__(self) -> str:
        """Return the criterion name."""
        return self.name


class Review(models.Model):
    # String reference: the reviews module never imports the games models.
    game = models.ForeignKey(
        "games.Game",
        on_delete=models.CASCADE,
        related_name="reviews",
        verbose_name="jeu",
    )
    # Computed by services.recompute_score: the weighted mean of the scored criteria, one decimal.
    score = models.DecimalField(
        "note /10",
        max_digits=3,
        decimal_places=1,
        validators=[MinValueValidator(MIN_SCORE), MaxValueValidator(MAX_SCORE)],
    )
    published_on = models.DateField("date", default=date.today)

    class Meta:
        ordering = ["-published_on", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(score__gte=MIN_SCORE, score__lte=MAX_SCORE),
                name="review_score_between_0_and_10",
            ),
        ]

    def __str__(self) -> str:
        """Return the review id and score."""
        return f"Review #{self.pk} - {str(self.score).replace('.', ',')}/10"


class CriterionScore(models.Model):
    """A review's score on one criterion; a null score means not applicable."""

    review = models.ForeignKey(
        Review, on_delete=models.CASCADE, related_name="criterion_scores", verbose_name="review"
    )
    criterion = models.ForeignKey(
        Criterion, on_delete=models.PROTECT, related_name="scores", verbose_name="critère"
    )
    score = models.PositiveSmallIntegerField(
        "note /10",
        null=True,
        blank=True,
        validators=[MinValueValidator(MIN_SCORE), MaxValueValidator(MAX_SCORE)],
        help_text="Laisser vide si le critère ne s'applique pas à ce jeu.",
    )

    class Meta:
        ordering = ["criterion__position", "criterion__pk"]
        verbose_name = "note par critère"
        verbose_name_plural = "notes par critère"
        constraints = [
            models.UniqueConstraint(
                fields=["review", "criterion"], name="criterion_score_unique_per_review"
            ),
            models.CheckConstraint(
                condition=models.Q(score__isnull=True)
                | models.Q(score__gte=MIN_SCORE, score__lte=MAX_SCORE),
                name="criterion_score_between_0_and_10",
            ),
        ]

    def __str__(self) -> str:
        """Return the criterion and its score."""
        value = "Non applicable" if self.score is None else f"{self.score}/10"
        return f"{self.criterion.name} : {value}"
