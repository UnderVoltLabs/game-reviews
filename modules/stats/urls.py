from django.urls import path

from modules.stats import views

app_name = "stats"

urlpatterns = [
    path("", views.summary, name="summary"),
]
