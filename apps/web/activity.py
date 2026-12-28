"""
The activity column of a ticket: history events and comments in one timeline.

People working on the ticket see who did what. The creator sees where it went
and what was said to them, never the names of the people handling it,
and never internal notes.
"""

from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.tickets.models import TicketEvent

Type = TicketEvent.Type
# events that happen by themselves (no "by ..." line)
AUTOMATIC = {Type.STEP_ACTIVATED, Type.RESOLVED}


def activity_for(ticket, viewer, tracking: bool) -> list[dict]:
    comments = ticket.comments.select_related("author").prefetch_related("attachments")
    events = ticket.events.exclude(type=Type.COMMENTED).select_related(
        "actor", "step__team", "step__user"
    )
    if tracking:
        comments = comments.filter(is_internal=False)
        events = events.filter(is_internal=False)

    items = [_event_item(event, viewer, tracking) for event in events]
    items += [
        {
            "kind": "comment",
            "at": comment.created_at,
            "who": comment.author if (not tracking or comment.author_id == viewer.pk) else None,
            "mine": comment.author_id == viewer.pk,
            "internal": comment.is_internal,
            "body": comment.body,
            "files": list(comment.attachments.all()),
        }
        for comment in comments
    ]
    return sorted(items, key=lambda item: item["at"], reverse=True)


def _event_item(event, viewer, tracking: bool) -> dict:
    queue = event.step.queue_label if event.step else ""
    mine = event.actor_id == viewer.pk
    payload = event.payload or {}

    texts = {
        Type.CREATED: _("Ticket created"),
        Type.UPDATED: _("Title or description changed"),
        Type.STEP_ACTIVATED: _("Arrived at %(queue)s") % {"queue": queue},
        Type.STEP_CLAIMED: _("Taken in charge at %(queue)s") % {"queue": queue},
        Type.STEP_UNCLAIMED: _("Released at %(queue)s") % {"queue": queue},
        Type.STEP_ASSIGNED: _("Assigned at %(queue)s") % {"queue": queue}
        if tracking
        else _("Assigned to %(name)s") % {"name": _full_name(payload.get("assignee", ""))},
        Type.STEP_COMPLETED: _("%(queue)s finished its step") % {"queue": queue},
        Type.STEP_SKIPPED: _("Step skipped at %(queue)s") % {"queue": queue},
        Type.STEP_ADDED: _("Forwarded to %(queue)s") % {"queue": queue},
        Type.SENT_BACK: _("Sent back by %(queue)s") % {"queue": queue},
        Type.RESUBMITTED: _("Sent again by the requester"),
        Type.RESOLVED: _("Resolved, waiting for the requester to confirm"),
        Type.REOPENED: _("Reopened by the requester"),
        Type.CLOSED: _("Closed automatically") if payload.get("automatic") else _("Closed"),
        Type.CANCELLED: _("Cancelled"),
        Type.PRIORITY_CHANGED: _("Priority changed to %(priority)s")
        % {"priority": _priority_label(payload.get("after"))},
    }
    return {
        "kind": "event",
        "type": event.type,
        "at": event.created_at,
        "text": texts.get(event.type, event.type),
        # the creator never sees who handled the ticket, only "you" for their own actions
        "actor": None
        if event.type in AUTOMATIC or event.actor is None or (tracking and not mine)
        else event.actor,
        "mine": mine,
    }


def _priority_label(value) -> str:
    from apps.tickets.models import Priority

    return str(Priority(value).label) if value in Priority.values else str(value)


def _full_name(username: str) -> str:
    user = User.objects.filter(username=username).first()
    return str(user) if user else username
