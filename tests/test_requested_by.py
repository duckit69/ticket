"""
Store workers share one account per store, so a ticket sent from a store says
who in the store is asking ("Demandé par (nom)"). Departments use personal accounts.
"""

import html

import pytest
from django.test import Client
from django.urls import reverse

from apps.tickets import services
from apps.tickets.errors import InvalidData
from apps.tickets.models import Ticket
from apps.tickets.services import Target


def page(user, url) -> str:
    client = Client()
    client.force_login(user)
    return html.unescape(client.get(url).content.decode())


def test_a_store_ticket_needs_the_name_of_who_asks(org):
    for blank in ("", "   "):
        with pytest.raises(InvalidData) as error:
            services.create_ticket(
                actor=org.store_boss,
                requested_by=blank,
                title="Till",
                targets=[Target(team=org.it)],
            )
        assert "requested_by" in error.value.details
    assert not Ticket.objects.exists()

    ticket = services.create_ticket(
        actor=org.store_boss,
        requested_by="  Lina   Benali ",
        title="Till",
        targets=[Target(team=org.it)],
    )
    assert ticket.requested_by_name == "Lina Benali"


def test_a_department_does_not_need_it(org):
    ticket = services.create_ticket(actor=org.hr_boss, title="Badge", targets=[Target(team=org.it)])
    assert ticket.requested_by_name == ""


def test_web_form_asks_stores_only_and_the_ticket_shows_it(org):
    url = reverse("web:new")
    assert "Demandé par (nom)" in page(org.store_boss, url)
    assert "Demandé par (nom)" not in page(org.hr_boss, url)

    client = Client()
    client.force_login(org.store_boss)
    refused = client.post(url, {"type": "general", "title": "Till", "targets": ["team:IT"]})
    assert refused.status_code == 200 and not Ticket.objects.exists()
    assert "qui fait la demande" in html.unescape(refused.content.decode())

    client.post(
        url,
        {"type": "general", "title": "Till", "targets": ["team:IT"], "requested_by": "Lina Benali"},
    )
    ticket = Ticket.objects.get()
    detail = reverse("web:ticket", args=[ticket.public_id])
    for user in (org.store_boss, org.it_sami):
        shown = page(user, detail)
        assert "Demandé par" in shown and "Lina Benali" in shown


def test_api_takes_and_returns_it(org, api):
    client = api(org.store_boss)
    body = {"title": "Till", "targets": [{"team": "IT"}]}
    missing = client.post("/api/v1/tickets/", body, format="json")
    assert missing.status_code == 400
    assert "requested_by" in missing.data["error"]["details"]

    created = client.post("/api/v1/tickets/", {**body, "requested_by": "Lina"}, format="json")
    assert created.status_code == 201 and created.data["requested_by"] == "Lina"
    seen_by_it = api(org.it_boss).get(f"/api/v1/tickets/{created.data['public_id']}/").data
    assert seen_by_it["requested_by"] == "Lina"
