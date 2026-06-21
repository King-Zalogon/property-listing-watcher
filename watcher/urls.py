from django.urls import path

from . import views

app_name = "watcher"

urlpatterns = [
    path("", views.matches_view, name="matches"),
    path("shutdown/", views.shutdown_view, name="shutdown"),
]
