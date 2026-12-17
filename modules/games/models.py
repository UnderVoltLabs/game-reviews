from django.db import models


class Game(models.Model):
    title = models.CharField("titre", max_length=200)
    platform = models.CharField("plateforme", max_length=100)
    image = models.ImageField("jaquette", upload_to="games/", blank=True)

    class Meta:
        ordering = ["title"]
        verbose_name = "jeu"
        verbose_name_plural = "jeux"

    def __str__(self) -> str:
        """Return the title and platform."""
        return f"{self.title} ({self.platform})"
