from django.urls import path

from modules.reviews import views

app_name = "reviews"

urlpatterns = [
    path("", views.home, name="home"),
    path("jeux/<int:game_id>/", views.game, name="game"),
]
