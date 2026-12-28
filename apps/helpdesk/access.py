"""
Who may edit the help desk tools.

A department manager edits the saved replies, FAQ articles and workflows of the
departments they manage, and sees their statistics. Super admins edit everything.
Store managers are managers of a store, not of a department: they get none of this.
"""

from apps.accounts.models import Membership, Team

Role = Membership.Role


def managed_departments(user):
    departments = Team.objects.filter(kind=Team.Kind.DEPARTMENT, is_active=True)
    if user.is_superuser:
        return departments
    return departments.filter(memberships__user=user, memberships__role=Role.MANAGER)


def is_department_manager(user) -> bool:
    return user.is_authenticated and managed_departments(user).exists()


def working_departments(user):
    """Departments the user works in (manager or member): their saved replies are offered."""
    departments = Team.objects.filter(kind=Team.Kind.DEPARTMENT, is_active=True)
    if user.is_superuser:
        return departments
    return departments.filter(
        memberships__user=user, memberships__role__in=[Role.MANAGER, Role.MEMBER]
    )


def can_edit_workflow(user, template) -> bool:
    if user.is_superuser:
        return True
    return (
        template.owner_team_id is not None
        and managed_departments(user).filter(pk=template.owner_team_id).exists()
    )
