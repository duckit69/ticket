"""
An area manager follows the tickets of the stores they supervise, like the store
itself sees them (where, not who), and cannot act for the store.
Later they will also validate or reject store requests.
"""

import html

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.models import Membership, Team, User
from apps.tickets import services
from apps.tickets.errors import NotAllowed
from apps.tickets.queries import is_handler, visible_tickets
from apps.tickets.services import Target


@pytest.fixture
def area_manager(org):
    user = User.objects.create_user("hicham", password="x", first_name="Hicham", last_name="Houfaf")
    sup = Team.objects.create(code="SUP", name="Superviseurs", kind=Team.Kind.DEPARTMENT)
    Membership.objects.create(user=user, team=sup, role=Membership.Role.MEMBER)
    org.store.supervisor = user
    org.store.save()
    return user


def store_ticket(org, title="Caisse bloquée"):
    return services.create_ticket(
        actor=org.store_boss, requested_by="Lina", title=title, targets=[Target(team=org.it)]
    )


def client_for(user) -> Client:
    client = Client()
    client.force_login(user)
    return client


def test_follows_tickets_sent_by_their_stores_only(org, area_manager):
    mine = store_ticket(org)
    other = services.create_ticket(actor=org.hr_boss, title="Badges", targets=[Target(team=org.it)])
    seen = set(visible_tickets(area_manager))
    assert mine in seen and other not in seen
    assert not is_handler(area_manager, mine)  # tracking view: where, not who


def test_does_not_see_confidential_tickets_about_the_store(org, area_manager, templates):
    arrival = services.create_ticket(
        actor=org.hr_boss, title="Arrivée", template_key="onboarding", store=org.store
    )
    assert arrival not in set(visible_tickets(area_manager))


def test_cannot_act_for_the_store(org, area_manager):
    ticket = store_ticket(org)
    with pytest.raises(NotAllowed):
        services.cancel(area_manager, ticket, "no", ticket.version)


def test_my_stores_page(org, area_manager):
    ticket = store_ticket(org)
    client = client_for(area_manager)
    page = html.unescape(client.get(reverse("web:my-stores")).content.decode())
    assert "Mes magasins" in page and ticket.title in page and "Lina" in page
    detail = html.unescape(
        client.get(reverse("web:ticket", args=[ticket.public_id])).content.decode()
    )
    assert ticket.title in detail and "Annuler ce ticket" not in detail
    # the menu link is only for supervisors
    assert "Mes magasins" not in client_for(org.it_sami).get(reverse("web:board")).content.decode()
