from django.urls import path
from django.utils.translation import gettext_lazy as _

from modules.reviews import views

app_name = "reviews"

urlpatterns = [
    path("", views.home, name="home"),
    path(_("jeux/<int:game_id>/"), views.game, name="game"),
]
