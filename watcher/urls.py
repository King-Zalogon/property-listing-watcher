from django.urls import path

from . import views

app_name = "watcher"

urlpatterns = [
    path("", views.matches_view, name="matches"),
    path("all/", views.all_listings_view, name="all_listings"),
    path("matches/seen/", views.toggle_seen_view, name="toggle_seen"),
    path("listing/<int:pk>/", views.listing_view, name="listing"),
    path("listing/triage/", views.triage_view, name="triage"),
    path("criteria/", views.criteria_view, name="criteria"),
    path("criteria/add/", views.criteria_add_view, name="criteria_add"),
    path("criteria/delete/", views.criteria_delete_view, name="criteria_delete"),
    path("duplicates/", views.duplicates_view, name="duplicates"),
    path("sites/", views.sites_view, name="sites"),
    path("sites/<int:pk>/health/", views.site_health_view, name="site_health"),
    path("sites/run/", views.run_site_view, name="run_site"),
    path("sites/run/status/", views.manual_run_status_view, name="manual_run_status"),
    path("sites/repair/", views.repair_view, name="repair"),
    path("runs/", views.runs_view, name="runs"),
    path("sites/sync/", views.sync_agencies_view, name="sync_agencies"),
    path("candidates/", views.candidates_view, name="candidates"),
    path("settings/", views.settings_view, name="settings"),
    path("shutdown/", views.shutdown_view, name="shutdown"),
]
