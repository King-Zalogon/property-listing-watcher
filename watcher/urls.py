from django.urls import path

from . import views

app_name = "watcher"

urlpatterns = [
    path("", views.matches_view, name="matches"),
]
