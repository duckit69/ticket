"""
Template editing in the Django admin.

1. Open a published version and use the action "Copy as a new draft".
2. Edit the draft: its request form (what the sender fills in) and its steps
   (add, remove, reorder, change forms).
3. Use the action "Publish" — new tickets use it from now on.
Published versions are read-only so running tickets are never affected.
"""

from django.contrib import admin, messages
from django.core.exceptions import ValidationError

from .models import StepDefinition, TemplateVersion, WorkflowTemplate


class StepInline(admin.TabularInline):
    model = StepDefinition
    extra = 0
    fields = ["position", "name", "team", "goes_to_ticket_store", "skippable", "fields"]

    def has_change_permission(self, request, obj=None):
        return obj is None or not obj.is_published

    has_add_permission = has_change_permission
    has_delete_permission = has_change_permission


class VersionInline(admin.TabularInline):
    model = TemplateVersion
    extra = 0
    fields = ["number", "published_at", "notes"]
    readonly_fields = fields
    show_change_link = True
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(WorkflowTemplate)
class WorkflowTemplateAdmin(admin.ModelAdmin):
    list_display = ["name", "key", "started_by", "is_confidential", "is_active", "current_version"]
    prepopulated_fields = {"key": ["name"]}
    inlines = [VersionInline]


@admin.register(TemplateVersion)
class TemplateVersionAdmin(admin.ModelAdmin):
    list_display = ["template", "number", "published_at", "notes"]
    list_filter = ["template"]
    inlines = [StepInline]
    actions = ["copy_as_draft", "publish"]

    def get_readonly_fields(self, request, obj=None):
        if obj and obj.is_published:
            return ["template", "number", "published_at", "notes", "request_fields"]
        return ["published_at"]

    @admin.action(description="Copy as a new draft")
    def copy_as_draft(self, request, queryset):
        for version in queryset:
            draft = version.copy_as_draft()
            messages.success(request, f"Created {draft}. Edit its steps, then publish it.")

    @admin.action(description="Publish (new tickets will use it)")
    def publish(self, request, queryset):
        for version in queryset:
            try:
                version.publish()
                messages.success(request, f"Published {version}.")
            except ValidationError as error:
                messages.error(request, f"{version}: {' '.join(error.messages)}")
