from django.urls import path

from modules.filters import views

app_name = "filters"

urlpatterns = [
    path("", views.results, name="results"),
    path("formulaire/", views.form, name="form"),
]
