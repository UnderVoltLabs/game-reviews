from django.urls import path
from django.utils.translation import gettext_lazy as _

from modules.stats import views

app_name = "stats"

urlpatterns = [
    path("", views.index, name="index"),
    path(_("resume/"), views.summary, name="summary"),
    path(_("plateformes/"), views.platforms, name="platforms"),
]
