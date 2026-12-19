from django.db import models


class Tag(models.Model):
    """A genre that groups games."""

    name = models.CharField("nom", max_length=50, unique=True)
    name_en = models.CharField(
        "nom anglais", max_length=50, blank=True, help_text="Pour la version anglaise du site."
    )
    slug = models.SlugField("identifiant", unique=True)
    games = models.ManyToManyField(
        "games.Game", related_name="tags", blank=True, verbose_name="jeux"
    )

    class Meta:
        ordering = ["name"]
        verbose_name = "genre"
        verbose_name_plural = "genres"

    def __str__(self) -> str:
        """Return the tag name."""
        return self.name
