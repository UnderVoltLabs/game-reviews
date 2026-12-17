from datetime import date

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

MIN_SCORE = 0
MAX_SCORE = 10


class Review(models.Model):
    # String reference: the reviews module never imports the games models.
    game = models.ForeignKey(
        "games.Game",
        on_delete=models.CASCADE,
        related_name="reviews",
        verbose_name="jeu",
    )
    score = models.PositiveSmallIntegerField(
        "note /10",
        validators=[MinValueValidator(MIN_SCORE), MaxValueValidator(MAX_SCORE)],
    )
    body = models.TextField("texte")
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
        return f"Review #{self.pk} - {self.score}/10"
