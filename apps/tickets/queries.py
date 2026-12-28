"""
Which tickets a user can see.

  - the creator sees their own tickets (only *where* they are, see serializers)
  - a store's supervisor (area manager) follows that store's tickets the same way:
    the ones the store sent, and the others about the store unless confidential
  - handlers see the full ticket:
      super admins: all
      anyone who has, had or was given a step
      managers of any team the ticket went through
      members of every team the ticket has reached (not confidential tickets)
"""

from datetime import timedelta

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import Membership

from .models import Ticket, TicketStep


def _handler_condition(user) -> Q:
    memberships = Membership.objects.filter(user=user)
    managed = memberships.filter(role=Membership.Role.MANAGER).values("team")
    working = memberships.filter(role__in=[Membership.Role.MANAGER, Membership.Role.MEMBER]).values(
        "team"
    )

    steps_of_user = TicketStep.objects.filter(
        Q(claimed_by=user) | Q(completed_by=user) | Q(user=user) | Q(team__in=managed)
    ).values("ticket")
    reached_my_team = TicketStep.objects.filter(
        team__in=working, activated_at__isnull=False, ticket__is_confidential=False
    ).values("ticket")

    return Q(pk__in=steps_of_user) | Q(pk__in=reached_my_team)


def _supervised_condition(user) -> Q:
    return Q(creator_team__supervisor=user) | Q(store__supervisor=user, is_confidential=False)


def visible_tickets(user):
    if user.is_superuser:
        return Ticket.objects.all()
    return Ticket.objects.filter(
        Q(creator=user) | _supervised_condition(user) | _handler_condition(user)
    )  # forward joins only: no duplicate rows


def supervised_tickets(user):
    """The tickets of the stores this person supervises (read-only follow-up)."""
    return Ticket.objects.filter(_supervised_condition(user))


def is_handler(user, ticket: Ticket) -> bool:
    """True if the user sees the full ticket (people's names, internal notes, form data)."""
    if user.is_superuser:
        return True
    return Ticket.objects.filter(pk=ticket.pk).filter(_handler_condition(user)).exists()


def my_queue(user):
    """Active steps the user can pick up or is working on."""
    memberships = Membership.objects.filter(user=user)
    managed = memberships.filter(role=Membership.Role.MANAGER).values("team")
    members_of = memberships.filter(role=Membership.Role.MEMBER).values("team")
    return (
        TicketStep.objects.filter(state=TicketStep.State.ACTIVE)
        .filter(
            Q(claimed_by=user)
            | Q(user=user)
            | Q(team__in=managed)
            | Q(team__in=members_of, ticket__is_confidential=False)
        )
        .select_related("ticket", "team", "claimed_by")
        .order_by("ticket__created_at")
    )


def handled_ids(user, tickets) -> set[int]:
    """Of these tickets, the ids where the user sees the full view (one query for a whole page)."""
    ids = [ticket.pk for ticket in tickets]
    if user.is_superuser:
        return set(ids)
    return set(
        Ticket.objects.filter(pk__in=ids)
        .filter(_handler_condition(user))
        .values_list("pk", flat=True)
    )


# --- Archive and deletion --------------------------------------------------


def archived_before():
    """Tickets closed (or cancelled) before this moment are archived."""
    return timezone.now() - timedelta(days=settings.ARCHIVE_CLOSED_AFTER_DAYS)


def without_archived(tickets):
    """Hide tickets closed more than ARCHIVE_CLOSED_AFTER_DAYS ago (open ones have no closed_at)."""
    return tickets.exclude(closed_at__lt=archived_before())


def is_archived(ticket: Ticket) -> bool:
    return ticket.closed_at is not None and ticket.closed_at < archived_before()


def deletion_date(ticket: Ticket):
    if ticket.closed_at is None:
        return None
    return ticket.closed_at + timedelta(days=settings.DELETE_CLOSED_AFTER_DAYS)
