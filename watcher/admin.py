"""Admin = the local human-in-the-loop UI (review, config, selector approval)."""
from django.contrib import admin

from .models import (
    DuplicateFlag,
    Listing,
    Notification,
    Observation,
    RosterCandidate,
    SearchCriteria,
    Site,
    SiteConfig,
    SiteHealth,
    SiteRun,
    ValuationRun,
    WatchRun,
)


class ObservationInline(admin.TabularInline):
    model = Observation
    extra = 0
    can_delete = False
    readonly_fields = (
        "scraped_at",
        "native_price",
        "native_currency",
        "covered_m2",
        "total_m2",
        "surface_kind",
        "rooms",
        "usd_equivalent",
        "cost_per_m2",
        "converted",
    )
    fields = readonly_fields
    ordering = ("-scraped_at",)


@admin.register(Site)
class SiteAdmin(admin.ModelAdmin):
    list_display = ("name", "platform", "enabled", "base_url")
    list_filter = ("platform", "enabled")
    search_fields = ("name", "base_url")


@admin.register(Listing)
class ListingAdmin(admin.ModelAdmin):
    list_display = (
        "publication_id",
        "property_type",
        "neighborhood",
        "address_block",
        "operation_type",
        "status",
        "latest_price",
        "latest_currency",
        "source_agency",
        "consecutive_misses",
        "last_seen",
    )
    list_filter = ("status", "operation_type", "property_type", "neighborhood_source", "neighborhood", "site")
    search_fields = ("publication_id", "address_block", "canonical_url")
    readonly_fields = ("first_seen", "last_seen", "canonical_url")
    inlines = [ObservationInline]


@admin.register(Observation)
class ObservationAdmin(admin.ModelAdmin):
    list_display = (
        "listing",
        "scraped_at",
        "native_price",
        "native_currency",
        "usd_equivalent",
        "covered_m2",
        "total_m2",
        "surface_kind",
        "cost_per_m2",
        "rooms",
        "converted",
    )
    list_filter = ("native_currency", "converted")
    date_hierarchy = "scraped_at"


@admin.register(DuplicateFlag)
class DuplicateFlagAdmin(admin.ModelAdmin):
    list_display = ("listing_a", "listing_b", "status", "created_at", "user_decision_at")
    list_filter = ("status",)


@admin.register(SearchCriteria)
class SearchCriteriaAdmin(admin.ModelAdmin):
    list_display = ("name", "enabled", "operation_type", "price_min", "price_max", "m2_min")


@admin.register(SiteConfig)
class SiteConfigAdmin(admin.ModelAdmin):
    list_display = ("site", "source_type", "selector_origin", "updated_at")
    list_filter = ("source_type", "selector_origin")


@admin.register(RosterCandidate)
class RosterCandidateAdmin(admin.ModelAdmin):
    list_display = ("url", "platform", "status", "listing_count", "logged_to_github", "updated_at")
    list_filter = ("status", "platform")
    search_fields = ("url", "reason")


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("kind", "key", "listing", "created_at")
    list_filter = ("kind",)


@admin.register(SiteHealth)
class SiteHealthAdmin(admin.ModelAdmin):
    list_display = (
        "site",
        "paused",
        "parse_anomaly",
        "last_run_at",
        "last_success_at",
        "active_count",
        "reserved_count",
        "delisted_count",
    )
    list_filter = ("paused", "parse_anomaly")

    @admin.display(description="active")
    def active_count(self, obj):
        return obj.site.listings.filter(status="active").count()

    @admin.display(description="reserved")
    def reserved_count(self, obj):
        return obj.site.listings.filter(status="reserved").count()

    @admin.display(description="delisted")
    def delisted_count(self, obj):
        return obj.site.listings.filter(status="delisted").count()


class SiteRunInline(admin.TabularInline):
    model = SiteRun
    extra = 0
    can_delete = False
    fields = readonly_fields = ("site_name", "outcome", "pages_fetched", "seen", "new_count",
                                "price_changes", "delisted", "note", "error")


@admin.register(WatchRun)
class WatchRunAdmin(admin.ModelAdmin):
    """Read-only history: rows are written by run_watch only."""
    list_display = ("started_at", "trigger", "status", "site_filter", "match_alerts_sent",
                    "health_alerts_sent", "new_duplicate_flags")
    list_filter = ("status", "trigger")
    inlines = [SiteRunInline]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ValuationRun)
class ValuationRunAdmin(admin.ModelAdmin):
    list_display = ("created_at", "rows", "passed", "note")
    readonly_fields = ("created_at", "rows", "alpha", "metrics", "passed", "note")
