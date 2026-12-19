from django.urls import path
from django.utils.translation import gettext_lazy as _

from modules.filters import views

app_name = "filters"

urlpatterns = [
    path("", views.results, name="results"),
    path(_("formulaire/"), views.form, name="form"),
]
