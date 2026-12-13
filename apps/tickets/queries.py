"""
Which tickets a user can see.

  - the creator sees their own tickets (only *where* they are, see serializers)
  - handlers see the full ticket:
      super admins: all
      anyone who has, had or was given a step
      managers of any team the ticket went through
      members of every team the ticket has reached (not confidential tickets)
"""

from django.db.models import Q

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


def visible_tickets(user):
    if user.is_superuser:
        return Ticket.objects.all()
    return Ticket.objects.filter(Q(creator=user) | _handler_condition(user))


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
