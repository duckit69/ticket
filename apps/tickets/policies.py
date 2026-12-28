"""
Who may do what. Every rule is a small function so it is easy to read and test.

Roles:
  super admin  (user.is_superuser)  everything, everywhere
  manager      of a team            assign, reassign, unclaim, skip; sees all tickets
                                    that went through the team, confidential included
  member       of a team            sees the team's queue and claims steps
                                    (not confidential ones: the manager assigns those)
  viewer       of a team            TV screen: sees the team board only
"""

from apps.accounts.models import Membership, Team

from .models import Ticket, TicketStep

Role = Membership.Role
WORKING_ROLES = {Role.MANAGER, Role.MEMBER}


def role_in(user, team: Team | None) -> str | None:
    if team is None or not user.is_authenticated:
        return None
    membership = Membership.objects.filter(user=user, team=team).only("role").first()
    return membership.role if membership else None


def is_manager_of(user, team: Team | None) -> bool:
    return user.is_superuser or role_in(user, team) == Role.MANAGER


def can_create_from(user, team: Team) -> bool:
    """Department members create tickets; in a store, only the store manager does."""
    if user.is_superuser:
        return True
    role = role_in(user, team)
    if team.is_store:
        return role == Role.MANAGER
    return role in WORKING_ROLES


def can_send_to(from_team: Team | None, target) -> bool:
    """
    Where a ticket may go, depending on who sends it.

      - a store sends only to departments (not to other stores, not to people);
        later: also to its own supervisor, once supervisors exist;
      - departments (and super admins without a team) send anywhere.
    `target` is a services.Target (a team or a user).
    """
    if from_team is None or not from_team.is_store:
        return True
    return target.team is not None and not target.team.is_store


def can_claim(user, step: TicketStep) -> bool:
    if step.user_id:
        return step.user_id == user.pk
    role = role_in(user, step.team)
    if step.ticket.is_confidential:
        return role == Role.MANAGER
    return role in WORKING_ROLES


def can_manage_step(user, step: TicketStep) -> bool:
    """Assign, reassign, unclaim someone else, skip."""
    if user.is_superuser:
        return True
    return step.team_id is not None and role_in(user, step.team) == Role.MANAGER


def can_work_on(user, step: TicketStep) -> bool:
    """Complete, send back or forward the step."""
    if step.claimed_by_id == user.pk:
        return True
    if step.claimed_by_id is None and can_claim(user, step):
        return True  # working on an unclaimed step claims it
    return can_manage_step(user, step)


def can_be_assigned(user, step: TicketStep) -> bool:
    if step.user_id:
        return True  # only super admins reassign personal steps (checked by the caller)
    return role_in(user, step.team) in WORKING_ROLES


def is_creator(user, ticket: Ticket) -> bool:
    return ticket.creator_id == user.pk


def can_act_as_creator(user, ticket: Ticket) -> bool:
    return user.is_superuser or is_creator(user, ticket)


def can_view_board(user, team: Team) -> bool:
    return user.is_superuser or role_in(user, team) is not None


def can_set_priority(user, ticket: Ticket) -> bool:
    """The creator, or someone working in a team the ticket is waiting on."""
    if user.is_superuser or is_creator(user, ticket):
        return True
    teams = ticket.steps.filter(state=TicketStep.State.ACTIVE, team__isnull=False).values("team")
    return Membership.objects.filter(user=user, team__in=teams, role__in=WORKING_ROLES).exists()
