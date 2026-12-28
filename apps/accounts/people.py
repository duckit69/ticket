"""
Adding and changing people and stores from the app, without the admin.

Who may do it: super admins, and the managers of the teams listed in the
PEOPLE_MANAGER_TEAMS setting (HR by default). They can add a person, put them in
teams with a role, deactivate them, give them a new temporary password, and add
a store with its shared account.

Limits for non-super admins: they never touch super admin or staff accounts,
never make anyone staff, and cannot deactivate themselves.

A temporary password is shown once to whoever created it; the person must
choose their own at their next sign-in (User.must_change_password).
Every change is recorded in the admin's history (LogEntry).
"""

import re
import secrets
import unicodedata

from django.conf import settings
from django.contrib.admin.models import ADDITION, CHANGE, LogEntry
from django.db import transaction
from django.utils.translation import gettext as _

from .models import Membership, Team, User

Role = Membership.Role


class PeopleError(Exception):
    """A change refused, with a message for the person who asked."""


# --- Who -----------------------------------------------------------------------


def can_manage_people(user) -> bool:
    if not user.is_authenticated or not user.is_active:
        return False
    if user.is_superuser:
        return True
    return Membership.objects.filter(
        user=user, role=Role.MANAGER, team__code__in=settings.PEOPLE_MANAGER_TEAMS
    ).exists()


def can_edit(actor, person: User) -> bool:
    """Non-super admins never edit super admin or staff accounts."""
    if not can_manage_people(actor):
        return False
    return actor.is_superuser or not (person.is_superuser or person.is_staff)


def _check(actor, person: User | None = None):
    if not can_manage_people(actor):
        raise PeopleError(_("You cannot manage people."))
    if person is not None and not can_edit(actor, person):
        raise PeopleError(_("Only a super admin can change this account."))


# --- Passwords and usernames ---------------------------------------------------


def temporary_password() -> str:
    """Easy to read aloud or copy: no 0/O or 1/l, e.g. kP7m-x3Qa-Hn4z."""
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789"
    return "-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(3))


def suggest_username(first_name: str, last_name: str) -> str:
    """Lina Benali -> l.benali (l.benali2 if taken)."""
    plain = unicodedata.normalize("NFKD", f"{first_name} {last_name}")
    plain = plain.encode("ascii", "ignore").decode().lower()
    words = re.findall(r"[a-z0-9]+", plain)
    if not words:
        return ""
    base = f"{words[0][0]}.{''.join(words[1:])}" if len(words) > 1 else words[0]
    name, number = base, 2
    while User.objects.filter(username__iexact=name).exists():
        name, number = f"{base}{number}", number + 1
    return name


def _clean_username(username: str) -> str:
    username = username.strip().lower()
    if not re.fullmatch(r"[a-z0-9._@+-]{2,150}", username):
        raise PeopleError(
            _("The username may use letters, digits and . _ @ + - only (no spaces or accents).")
        )
    return username


# --- People --------------------------------------------------------------------


@transaction.atomic
def create_person(
    actor, *, first_name: str, last_name: str, username: str, email: str, team: Team, role: str
) -> tuple[User, str]:
    """A new person in one team. Returns the user and their temporary password."""
    _check(actor)
    username = _clean_username(username)
    if User.objects.filter(username__iexact=username).exists():
        raise PeopleError(_("This username is already used."))
    _check_role(role)
    password = temporary_password()
    user = User(
        username=username,
        first_name=first_name.strip(),
        last_name=last_name.strip(),
        email=email.strip().lower(),
        must_change_password=True,
    )
    user.set_password(password)
    user.save()
    Membership.objects.create(user=user, team=team, role=role)
    _log(actor, user, ADDITION, f"Added to {team.code} as {role}")
    return user, password


@transaction.atomic
def update_person(actor, person: User, *, first_name: str, last_name: str, email: str) -> None:
    _check(actor, person)
    person.first_name, person.last_name = first_name.strip(), last_name.strip()
    person.email = email.strip().lower()
    person.save(update_fields=["first_name", "last_name", "email"])
    _log(actor, person, CHANGE, "Name or email changed")


@transaction.atomic
def set_active(actor, person: User, active: bool) -> None:
    _check(actor, person)
    if person == actor and not active:
        raise PeopleError(_("You cannot deactivate your own account."))
    person.is_active = active
    person.save(update_fields=["is_active"])
    _log(actor, person, CHANGE, "Activated" if active else "Deactivated")


@transaction.atomic
def set_membership(actor, person: User, team: Team, role: str) -> None:
    """Add the person to a team, or change their role there."""
    _check(actor, person)
    _check_role(role)
    Membership.objects.update_or_create(user=person, team=team, defaults={"role": role})
    _log(actor, person, CHANGE, f"{team.code}: {role}")


@transaction.atomic
def remove_membership(actor, person: User, team: Team) -> None:
    _check(actor, person)
    if person == actor and team.code in settings.PEOPLE_MANAGER_TEAMS:
        raise PeopleError(_("You cannot remove yourself from this team."))
    Membership.objects.filter(user=person, team=team).delete()
    _log(actor, person, CHANGE, f"Removed from {team.code}")


@transaction.atomic
def reset_password(actor, person: User) -> str:
    """A new temporary password, to change at the next sign-in."""
    _check(actor, person)
    password = temporary_password()
    person.set_password(password)
    person.must_change_password = True
    person.save(update_fields=["password", "must_change_password"])
    _log(actor, person, CHANGE, "Temporary password")
    return password


def _check_role(role: str) -> None:
    if role not in Role.values:
        raise PeopleError(_("Unknown role."))


# --- Stores --------------------------------------------------------------------


@transaction.atomic
def create_store(
    actor, *, name: str, email: str, code: str = "", supervisor: User | None = None
) -> tuple[Team, User, str]:
    """
    A store and its shared account (username = the mailbox before "@"), manager of
    the store. Without a Cegid code yet, the store gets a temporary one (T01, T02...).
    """
    _check(actor)
    name, email, code = " ".join(name.split()), email.strip().lower(), code.strip().upper()
    if not name or "@" not in email:
        raise PeopleError(_("A store needs a name and its mailbox."))
    username = _clean_username(email.split("@", 1)[0])
    if User.objects.filter(username__iexact=username).exists():
        raise PeopleError(_("An account already uses this mailbox."))
    if code and Team.objects.filter(code__iexact=code).exists():
        raise PeopleError(_("This store code is already used."))
    store = Team.objects.create(
        code=code or _next_temporary_code(),
        name=name,
        kind=Team.Kind.STORE,
        supervisor=supervisor,
    )
    password = temporary_password()
    account = User(username=username, email=email, first_name=name, must_change_password=True)
    account.set_password(password)
    account.save()
    Membership.objects.create(user=account, team=store, role=Role.MANAGER)
    _log(actor, account, ADDITION, f"Store {store.code} account")
    return store, account, password


def _next_temporary_code() -> str:
    used = {
        int(code[1:])
        for code in Team.objects.filter(code__regex=r"^T[0-9]+$").values_list("code", flat=True)
    }
    number = 1
    while number in used:
        number += 1
    return f"T{number:02d}"


def supervisors():
    """People who can follow stores: the members of the supervisors' team."""
    return User.objects.filter(
        is_active=True, memberships__team__code=settings.SUPERVISORS_TEAM
    ).order_by("last_name", "first_name")


def _log(actor, person: User, flag: int, message: str) -> None:
    LogEntry.objects.log_actions(
        user_id=actor.pk,
        queryset=[person],
        action_flag=flag,
        change_message=message,
        single_object=True,
    )
