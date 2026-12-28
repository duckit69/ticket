from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import ApiClient, Membership, Team, User


class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 1
    autocomplete_fields = ["team"]


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    inlines = [MembershipInline]
    list_display = ["username", "first_name", "last_name", "is_superuser", "rate_tier", "is_active"]
    fieldsets = (
        *BaseUserAdmin.fieldsets,
        ("Ticket service", {"fields": ("rate_tier", "preferred_language")}),
    )


@admin.register(Team)
class TeamAdmin(admin.ModelAdmin):
    list_display = ["code", "name", "kind", "supervisor", "is_active"]
    list_filter = ["kind", "is_active", "supervisor"]
    search_fields = ["code", "name"]
    autocomplete_fields = ["supervisor"]


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ["user", "team", "role"]
    list_filter = ["role", "team__kind", "team"]
    search_fields = ["user__username", "team__code"]


@admin.register(ApiClient)
class ApiClientAdmin(admin.ModelAdmin):
    list_display = ["name", "service_user", "key_prefix", "rate_tier", "is_active", "last_used_at"]
    readonly_fields = ["key_prefix", "created_at", "last_used_at"]
    actions = ["rotate_key"]

    def save_model(self, request, obj, form, change):
        if not change:
            self._show_key_once(request, obj.issue_key())
        super().save_model(request, obj, form, change)

    @admin.action(description="Issue a new key (the old one stops working)")
    def rotate_key(self, request, queryset):
        for client in queryset:
            key = client.issue_key()
            client.save()
            self._show_key_once(request, key, client.name)

    @staticmethod
    def _show_key_once(request, key, name=""):
        messages.warning(
            request,
            f"API key {name}: {key} — copy it now, it will not be shown again.",
        )
