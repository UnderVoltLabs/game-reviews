from django.urls import path

from modules.tags import views

app_name = "tags"

urlpatterns = [
    path("", views.tag_list, name="list"),
    path("<slug:slug>/", views.tag_detail, name="detail"),
]
