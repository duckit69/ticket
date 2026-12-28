"""Human text for events, in the reader's language (fr, ar, en)."""

from django.utils.translation import gettext as _


def describe(event) -> str:
    from apps.tickets.models import TicketEvent

    Type = TicketEvent.Type
    ticket = event.ticket.public_id
    step = event.step.queue_label if event.step else ""
    texts = {
        Type.STEP_ACTIVATED: _("%(ticket)s is waiting for %(step)s."),
        Type.STEP_ASSIGNED: _("%(ticket)s was assigned to you."),
        Type.SENT_BACK: _("%(ticket)s was sent back to you."),
        Type.RESOLVED: _("%(ticket)s is resolved. Please confirm or reopen it."),
        Type.REOPENED: _("%(ticket)s was reopened."),
        Type.COMMENTED: _("New comment on %(ticket)s."),
        Type.PRIORITY_CHANGED: _("%(ticket)s is now urgent."),
    }
    template = texts.get(event.type, _("%(ticket)s was updated."))
    return template % {"ticket": ticket, "step": step}
