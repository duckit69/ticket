"""
Processes with a request form, filled by the sender: here a store asks for Cegid
accounts for its new workers; HR confirms the hiring, then IT creates the accounts.
"""

import html

import pytest
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse

from apps.tickets import services
from apps.tickets.errors import InvalidData, NotAllowed
from apps.tickets.models import Ticket, TicketStatus
from apps.web.forms import describe_answers, read_request_data
from apps.workflows.fields import clean_step_data, validate_field_spec
from apps.workflows.models import WorkflowTemplate

TWO_PEOPLE = {
    "people": [
        {"full_name": "Bilel Bouzidi", "job": "Conseiller de vente"},
        {"full_name": "Aymen Djouada", "job": "2ème adjoint responsable"},
    ]
}
COLUMNS = [
    {"name": "full_name", "label": "Nom", "type": "text", "required": True},
    {"name": "job", "label": "Poste", "type": "choice", "choices": ["A", "B"]},
]
ROWS = [
    {"name": "people", "label": "Personnes", "type": "rows", "required": True, "columns": COLUMNS}
]


def client_for(user) -> Client:
    client = Client()
    client.force_login(user)
    return client


# --- The "rows" field -------------------------------------------------------


def test_rows_spec_needs_simple_columns():
    validate_field_spec(ROWS)
    with pytest.raises(ValidationError):
        validate_field_spec([{"name": "people", "type": "rows"}])
    with pytest.raises(ValidationError):
        validate_field_spec([{"name": "p", "type": "rows", "columns": ROWS}])  # no rows in rows
    with pytest.raises(ValidationError):
        validate_field_spec([{"name": "p", "type": "rows", "columns": [{"name": "password"}]}])


def test_rows_are_checked_line_by_line():
    cleaned = clean_step_data(
        ROWS, {"people": [{"full_name": "Bilel", "job": "A"}, {"full_name": "", "job": ""}]}
    )
    assert cleaned == {"people": [{"full_name": "Bilel", "job": "A"}]}  # empty line dropped

    with pytest.raises(ValidationError) as error:
        clean_step_data(ROWS, {"people": [{"full_name": "Bilel"}, {"job": "Z"}]})
    message = error.value.message_dict["people"][0]
    assert "line 2" in message and "Nom" in message and "Poste" in message

    with pytest.raises(ValidationError):
        clean_step_data(ROWS, {"people": [{"full_name": "", "job": ""}]})  # required
    with pytest.raises(ValidationError):
        clean_step_data(ROWS, {"people": "Bilel"})
    with pytest.raises(ValidationError):
        clean_step_data(ROWS, {"people": [{"full_name": str(i)} for i in range(21)]})


# --- Who may send it, and the request form ---------------------------------


def test_store_sends_cegid_request_and_it_follows_hr_then_it(org, templates):
    ticket = services.create_ticket(
        actor=org.store_boss,
        requested_by="Lina Benali",
        title="",
        template_key="compte-cegid",
        request_data=TWO_PEOPLE,
    )
    assert ticket.title == "Création de compte Cegid – Bilel Bouzidi, Aymen Djouada"
    assert ticket.store == org.store
    assert ticket.request_data == TWO_PEOPLE
    assert [s.team.code for s in ticket.steps.order_by("position")] == ["HR", "IT"]

    with pytest.raises(InvalidData):
        services.complete_step(org.hr_boss, ticket, ticket.steps.get(position=0).pk, data={})
    services.complete_step(
        org.hr_boss, ticket, ticket.steps.get(position=0).pk, data={"hired": True}
    )
    ticket.refresh_from_db()
    services.claim_step(org.it_sami, ticket, ticket.steps.get(position=1).pk)
    services.complete_step(
        org.it_sami,
        ticket,
        ticket.steps.get(position=1).pk,
        data={"logins": "bbouzidi\nadjouada"},
    )
    ticket.refresh_from_db()
    assert ticket.status == TicketStatus.RESOLVED


def test_request_form_is_required_and_checked(org, templates):
    with pytest.raises(InvalidData) as error:
        services.create_ticket(
            actor=org.store_boss, requested_by="Lina Benali", title="", template_key="compte-cegid"
        )
    assert "people" in error.value.details
    with pytest.raises(InvalidData):
        services.create_ticket(
            actor=org.store_boss,
            requested_by="Lina Benali",
            title="",
            template_key="compte-cegid",
            request_data={"people": [{"full_name": "X", "job": "Pilote"}]},
        )
    assert not Ticket.objects.exists()


def test_who_can_start_a_process(org, templates):
    with pytest.raises(NotAllowed):
        services.create_ticket(
            actor=org.hr_boss, title="", template_key="compte-cegid", request_data=TWO_PEOPLE
        )
    with pytest.raises(NotAllowed):
        services.create_ticket(
            actor=org.store_boss,
            requested_by="Lina Benali",
            title="Arrivée",
            template_key="onboarding",
            store=org.store,
        )
    # the super admin, sending without a team, may start anything
    services.create_ticket(
        actor=org.admin, title="", template_key="compte-cegid", request_data=TWO_PEOPLE
    )


def test_general_ticket_has_no_request_form_and_needs_a_title(org):
    with pytest.raises(InvalidData):
        services.create_ticket(
            actor=org.hr_boss,
            title="Test",
            targets=[services.Target(team=org.it)],
            request_data={"x": 1},
        )
    with pytest.raises(InvalidData):
        services.create_ticket(actor=org.hr_boss, title=" ", targets=[services.Target(team=org.it)])


def test_new_draft_keeps_the_request_form(templates):
    version = WorkflowTemplate.objects.get(key="compte-cegid").current_version()
    draft = version.copy_as_draft()
    assert draft.request_fields == version.request_fields
    version.request_fields = []
    with pytest.raises(ValidationError):
        version.clean()  # published: read-only


# --- Web --------------------------------------------------------------------


class Post(dict):
    """A QueryDict stand-in: getlist for the rows columns."""

    def getlist(self, key):
        value = self.get(key, [])
        return value if isinstance(value, list) else [value]


def test_rows_posted_column_by_column_are_rebuilt():
    post = Post(
        {"req_people__full_name": ["Bilel", "Aymen", ""], "req_people__job": ["A", "B", ""]}
    )
    data = read_request_data(ROWS, post)
    assert data["people"][:2] == [
        {"full_name": "Bilel", "job": "A"},
        {"full_name": "Aymen", "job": "B"},
    ]
    shown = describe_answers(ROWS, clean_step_data(ROWS, data))
    assert shown == [
        {
            "label": "Personnes",
            "columns": ["Nom", "Poste"],
            "rows": [["Bilel", "A"], ["Aymen", "B"]],
        }
    ]


def test_store_manager_sends_it_from_the_web(org, templates):
    client = client_for(org.store_boss)
    form = html.unescape(client.get(reverse("web:new")).content.decode())
    assert 'data-type="compte-cegid"' in form and "Ajouter une ligne" in form
    response = client.post(
        reverse("web:new"),
        {
            "requested_by": "Lina Benali",
            "type": "compte-cegid",
            "title": "",
            "req_people__full_name": ["Bilel Bouzidi", "Aymen Djouada"],
            "req_people__job": ["Conseiller de vente", "2ème adjoint responsable"],
            "req_people__start_date": ["2027-01-04", ""],
        },
    )
    ticket = Ticket.objects.get()
    assert response.status_code == 302
    assert ticket.request_data["people"][0] == {
        "full_name": "Bilel Bouzidi",
        "job": "Conseiller de vente",
        "start_date": "2027-01-04",
    }

    # everyone on the route sees the people in the request; the sender too
    for user in (org.hr_ana, org.store_boss):
        page = html.unescape(client_for(user).get(ticket_url(ticket)).content.decode())
        assert "Aymen Djouada" in page and "2ème adjoint responsable" in page


def test_web_keeps_typed_lines_after_an_error(org, templates):
    response = client_for(org.store_boss).post(
        reverse("web:new"),
        {
            "requested_by": "Lina Benali",
            "type": "compte-cegid",
            "req_people__full_name": ["Bilel Bouzidi"],
            "req_people__job": [""],
        },
    )
    page = html.unescape(response.content.decode())
    assert response.status_code == 200 and not Ticket.objects.exists()
    assert 'value="Bilel Bouzidi"' in page and "Poste" in page


def test_teams_see_what_hr_filled_in(org, templates):
    ticket = services.create_ticket(
        actor=org.store_boss,
        requested_by="Lina Benali",
        title="",
        template_key="compte-cegid",
        request_data=TWO_PEOPLE,
    )
    services.complete_step(
        org.hr_boss, ticket, ticket.steps.get(position=0).pk, data={"hired": True}
    )
    it_page = html.unescape(client_for(org.it_sami).get(ticket_url(ticket)).content.decode())
    assert "Ces personnes sont bien recrutées dans ce magasin" in it_page
    store_page = html.unescape(client_for(org.store_boss).get(ticket_url(ticket)).content.decode())
    assert "Ces personnes sont bien recrutées dans ce magasin" not in store_page


def ticket_url(ticket) -> str:
    return reverse("web:ticket", args=[ticket.public_id])


# --- API --------------------------------------------------------------------


def test_api_lists_and_creates_with_a_request_form(org, templates, api):
    client = api(org.store_boss)
    types = client.get("/api/v1/ticket-types/").json()
    cegid = next(t for t in types if t["key"] == "compte-cegid")
    assert cegid["started_by"] == "stores" and cegid["request_fields"][0]["type"] == "rows"

    response = client.post(
        "/api/v1/tickets/",
        {"template": "compte-cegid", "request_data": TWO_PEOPLE, "requested_by": "Lina"},
        format="json",
    )
    assert response.status_code == 201, response.content
    assert response.json()["request_data"] == TWO_PEOPLE

    bad = client.post(
        "/api/v1/tickets/",
        {"template": "compte-cegid", "request_data": {}, "requested_by": "Lina"},
        format="json",
    )
    assert bad.status_code == 400
