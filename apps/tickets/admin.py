"""
Read-only views of tickets for super admins (debugging, support).
Changes always go through the API so that every change is an event.
"""

from django.contrib import admin

from .models import Comment, Ticket, TicketEvent, TicketStep


class ReadOnlyInline(admin.TabularInline):
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class StepInline(ReadOnlyInline):
    model = TicketStep
    fields = ["position", "name", "team", "user", "state", "claimed_by", "completed_at"]
    readonly_fields = fields


class CommentInline(ReadOnlyInline):
    model = Comment
    fields = ["created_at", "author", "is_internal", "body"]
    readonly_fields = fields


class EventInline(ReadOnlyInline):
    model = TicketEvent
    fields = ["id", "created_at", "type", "actor", "step", "status_after", "payload"]
    readonly_fields = fields


@admin.register(Ticket)
class TicketAdmin(admin.ModelAdmin):
    list_display = ["public_id", "title", "status", "creator", "store", "created_at"]
    list_filter = ["status", "is_confidential", "template_version__template"]
    search_fields = ["public_id", "title", "creator__username"]
    inlines = [StepInline, CommentInline, EventInline]

    def has_change_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
