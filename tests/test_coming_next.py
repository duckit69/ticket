"""Managers see, read-only, the tickets whose next stop is their team."""

import html

from django.test import Client
from django.urls import reverse

from apps.accounts.models import Team
from apps.tickets import services
from apps.tickets.services import Target


def board(user, team_code) -> str:
    client = Client()
    client.force_login(user)
    return html.unescape(client.get(reverse("web:board"), {"team": team_code}).content.decode())


def send(org, title, targets):
    return services.create_ticket(
        actor=org.store_boss, requested_by="Lina", title=title, targets=targets
    )


def test_managers_see_what_comes_next(org):
    ticket = send(org, "Comptes Cegid", [Target(team=org.hr), Target(team=org.it)])

    it_manager = board(org.it_boss, "IT")
    assert "Coming next" in it_manager or "À venir" in it_manager
    assert "Comptes Cegid" in it_manager
    assert "Ressources humaines" in it_manager  # where it is now
    assert "Prendre" not in it_manager.split("lane-coming")[1]  # read-only

    # members do not get the column, and the ticket is not to take yet
    member = board(org.it_sami, "IT")
    assert "lane-coming" not in member and "Comptes Cegid" not in member

    # once HR is done, it leaves "coming next" and is in "to take"
    services.complete_step(org.hr_boss, ticket, ticket.steps.get(position=0).pk)
    after = board(org.it_boss, "IT")
    coming = after.split("lane-coming")[1]
    assert "Comptes Cegid" not in coming
    assert "Comptes Cegid" in after.split("lane-coming")[0]


def test_only_the_very_next_stop(org):
    log = Team.objects.create(code="LOG", name="Logistique", kind=Team.Kind.DEPARTMENT)
    send(org, "Loin derrière", [Target(team=org.hr), Target(team=log), Target(team=org.it)])
    coming = board(org.it_boss, "IT").split("lane-coming")[1]
    assert "Loin derrière" not in coming


def test_parallel_tickets_are_to_take_not_coming(org):
    parallel = services.create_ticket(
        actor=org.store_boss,
        requested_by="Lina",
        title="Tous ensemble",
        targets=[Target(team=org.hr), Target(team=org.it)],
        parallel=True,
    )
    shown = board(org.it_boss, "IT")
    assert "Tous ensemble" in shown.split("lane-coming")[0]  # already to take
    assert "Tous ensemble" not in shown.split("lane-coming")[1]
    assert parallel.steps.count() == 2


def test_a_ticket_is_in_one_column_only(org):
    twice = send(org, "Deux étapes IT", [Target(team=org.it), Target(team=org.it)])
    back = send(org, "Renvoyé", [Target(team=org.hr), Target(team=org.it)])
    services.send_back(org.hr_boss, back, back.steps.get(position=0).pk, reason="Quel modèle ?")
    shown = board(org.it_boss, "IT")
    coming = shown.split("lane-coming")[1]
    assert "Deux étapes IT" in shown.split("lane-coming")[0] and "Deux étapes IT" not in coming
    assert "Renvoyé" not in coming
    assert twice.steps.count() == 2
