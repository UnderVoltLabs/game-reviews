from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

MEDIA_KIND_CHOICES = [
    ("box_3d", "Boîte 3D"),
    ("wheel", "Logo"),
    ("screenshot", "Capture d'écran"),
    ("title_screen", "Écran-titre"),
    ("fanart", "Fan art"),
    ("support", "Support"),
    ("video", "Vidéo"),
    ("manual", "Manuel"),
]


class Game(models.Model):
    title = models.CharField("titre", max_length=200)
    platform = models.CharField("plateforme", max_length=100)
    image = models.ImageField("jaquette", upload_to="games/", blank=True)
    screenscraper_id = models.PositiveIntegerField(
        "identifiant ScreenScraper", unique=True, null=True, blank=True
    )
    screenscraper_system_id = models.PositiveIntegerField(
        "système ScreenScraper", null=True, blank=True
    )
    release_date = models.DateField("date de sortie", null=True, blank=True)
    publisher = models.CharField("éditeur", max_length=200, blank=True)
    developer = models.CharField("développeur", max_length=200, blank=True)
    players = models.CharField("joueurs", max_length=50, blank=True)
    synopsis = models.TextField("synopsis", blank=True)
    synopsis_en = models.TextField(
        "synopsis anglais", blank=True, help_text="Pour la version anglaise du site."
    )
    community_rating = models.DecimalField(
        "note de la communauté",
        max_digits=3,
        decimal_places=1,
        null=True,
        blank=True,
        validators=[MinValueValidator(0), MaxValueValidator(10)],
    )

    class Meta:
        ordering = ["title"]
        verbose_name = "jeu"
        verbose_name_plural = "jeux"

    def __str__(self) -> str:
        """Return the title and platform."""
        return f"{self.title} ({self.platform})"


class GameMedia(models.Model):
    game = models.ForeignKey(
        Game, on_delete=models.CASCADE, related_name="media", verbose_name="jeu"
    )
    kind = models.CharField("type", max_length=20, choices=MEDIA_KIND_CHOICES)
    file = models.FileField("fichier", upload_to="games/media/")
    position = models.PositiveSmallIntegerField("position", default=0)

    class Meta:
        ordering = ["kind", "position"]
        verbose_name = "média"
        verbose_name_plural = "médias"

    def __str__(self) -> str:
        """Return the kind and file name."""
        return f"{self.kind}: {self.file.name}"
