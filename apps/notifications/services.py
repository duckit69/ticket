"""
Who gets notified for each event. The person who made the change is never notified.

  step.activated   the person the step was sent to or given back to, else the team
                   (managers only for confidential tickets)
  step.assigned    the new assignee
  ticket.sent_back the creator if it came back to them, else the people it went back to
  ticket.resolved  the creator ("please confirm")
  ticket.reopened  the people who get the ticket back
  ticket.priority_changed  to urgent: the people on the active steps (or their team)
  ticket.commented the creator and the people on the active steps
                   (internal notes: only the people on the active steps)
"""

from apps.accounts.models import Membership, User

from .models import Notification


def notify_for_event(event) -> None:
    recipients = _recipients(event)
    recipients.discard(event.actor_id)
    Notification.objects.bulk_create(
        [Notification(user_id=user_id, event=event) for user_id in recipients],
        ignore_conflicts=True,
    )


def _recipients(event) -> set[int]:
    from apps.tickets.models import TicketEvent, TicketStatus, TicketStep

    Type = TicketEvent.Type
    ticket = event.ticket
    people_on_active_steps = set(
        ticket.steps.filter(state=TicketStep.State.ACTIVE, claimed_by__isnull=False).values_list(
            "claimed_by", flat=True
        )
    )

    if event.type == Type.STEP_ACTIVATED:
        return _people_for_step(event.step, ticket.is_confidential)
    if event.type == Type.STEP_ASSIGNED:
        return {event.payload["assignee_id"]}
    if event.type == Type.SENT_BACK:
        if event.status_after == TicketStatus.WAITING_ON_REQUESTER:
            return {ticket.creator_id}
        return set()  # the step.activated events that follow notify those people
    if event.type == Type.RESOLVED:
        return {ticket.creator_id}
    if event.type == Type.PRIORITY_CHANGED:
        if event.payload.get("after") != "urgent":
            return set()
        people = set()
        for step in ticket.steps.filter(state=TicketStep.State.ACTIVE):
            people |= _people_for_step(step, ticket.is_confidential)
        return people
    if event.type == Type.COMMENTED:
        if event.is_internal:
            return people_on_active_steps
        return people_on_active_steps | {ticket.creator_id}
    return set()


def _people_for_step(step, confidential: bool) -> set[int]:
    if step.claimed_by_id:  # sent to one person, or given back to who did it before
        return {step.claimed_by_id}
    if step.user_id:
        return {step.user_id}
    roles = [Membership.Role.MANAGER]
    if not confidential:
        roles.append(Membership.Role.MEMBER)
    return set(
        User.objects.filter(
            memberships__team=step.team, memberships__role__in=roles, is_active=True
        ).values_list("pk", flat=True)
    )
