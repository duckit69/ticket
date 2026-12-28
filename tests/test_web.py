"""The web app: board, list, ticket page, actions, new ticket, notifications."""

import html
from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.tickets import services
from apps.tickets.models import Ticket, TicketStep
from apps.tickets.services import Target
from apps.web.forms import read_step_data, read_targets
from apps.web.templatetags.web import ago, icon, initials, tint


@pytest.fixture
def browser(org):
    """browser(user) -> a logged-in Django test client."""

    def make(user):
        client = Client()
        client.force_login(user)
        return client

    return make


def send_to_it(org, title="Till frozen", creator=None):
    return services.create_ticket(
        actor=creator or org.store_boss,
        requested_by="Lina Benali",
        title=title,
        targets=[Target(team=org.it)],
    )


def page(response) -> str:
    return html.unescape(response.content.decode())


# --- Access and landing -----------------------------------------------------


def test_pages_need_login(db):
    for url in ("/", "/board/", "/tickets/", "/tickets/new/", "/notifications/"):
        response = Client().get(url)
        assert response.status_code == 302 and "/accounts/login/" in response["Location"]


def test_department_people_land_on_the_board_store_managers_on_their_requests(org, browser):
    assert browser(org.it_sami).get("/")["Location"] == "/board/"
    assert browser(org.store_boss).get("/")["Location"] == "/tickets/mine/"
    assert browser(org.outsider).get("/board/")["Location"] == "/tickets/mine/"


def test_login_goes_to_the_app(org):
    response = Client().post("/accounts/login/", {"username": "it_sami", "password": "pw-123456!"})
    assert response["Location"] == "/"


# --- Board ------------------------------------------------------------------


def test_board_columns(org, browser):
    waiting = send_to_it(org, "Printer")
    taken = send_to_it(org, "Scanner")
    services.claim_step(org.it_sami, taken, taken.steps.get().pk)
    back = send_to_it(org, "Badge reader")
    services.send_back(org.it_sami, back, back.steps.get().pk, "Which one?")
    done = send_to_it(org, "Wi-Fi")
    services.complete_step(org.it_sami, done, done.steps.get().pk)

    columns = {c["key"]: c["cards"] for c in browser(org.it_sami).get("/board/").context["columns"]}
    assert [c["ticket"] for c in columns["to_take"]] == [waiting]
    assert [c["ticket"] for c in columns["in_progress"]] == [taken]
    assert [c["ticket"] for c in columns["waiting"]] == [back]
    assert [c["ticket"] for c in columns["resolved"]] == [done]
    assert columns["to_take"][0]["can_claim"] is True


def test_take_from_the_board(org, browser):
    ticket = send_to_it(org)
    step = ticket.steps.get()
    sami = browser(org.it_sami)
    response = sami.post(
        f"/tickets/{ticket.public_id}/claim/", {"step": step.pk, "next": "/board/"}, follow=True
    )
    assert response.redirect_chain[-1][0] == "/board/"
    assert "Vous avez pris le ticket." in page(response)
    step.refresh_from_db()
    assert step.claimed_by == org.it_sami


def test_confidential_tickets_on_the_board(org, templates, browser):
    ticket = services.create_ticket(actor=org.hr_boss, title="Leaving", template_key="offboarding")
    step = ticket.steps.get(position=0)

    def to_take(user):
        columns = browser(user).get("/board/?team=HR").context["columns"]
        return [c["ticket"] for c in columns[0]["cards"]]

    assert to_take(org.hr_ana) == []  # members do not see it waiting
    assert to_take(org.hr_boss) == [ticket]  # the manager does
    services.assign_step(org.hr_boss, ticket, step.pk, org.hr_ana)
    in_progress = browser(org.hr_ana).get("/board/?team=HR").context["columns"][1]["cards"]
    assert [c["ticket"] for c in in_progress] == [ticket]  # given to her: she sees it


def test_team_switch_is_remembered(org, browser):
    from apps.accounts.models import Membership

    Membership.objects.create(user=org.it_sami, team=org.hr)
    sami = browser(org.it_sami)
    assert sami.get("/board/?team=HR").context["team"] == org.hr
    assert sami.get("/board/").context["team"] == org.hr
    assert sami.get("/board/?team=IT").context["team"] == org.it


def test_board_marks_late_cards(org, browser):
    ticket = send_to_it(org)
    TicketStep.objects.filter(ticket=ticket).update(activated_at=timezone.now() - timedelta(days=2))
    assert 'class="card late"' in page(browser(org.it_sami).get("/board/"))


# --- List -------------------------------------------------------------------


def test_list_filters_and_search(org, browser):
    send_to_it(org, "Printer")
    send_to_it(org, "Badge reader", creator=org.hr_ana)
    sami = browser(org.it_sami)
    assert sami.get("/tickets/").context["page"].paginator.count == 2
    assert sami.get("/tickets/?search=badge").context["page"].paginator.count == 1
    assert sami.get("/tickets/?store=011").context["page"].paginator.count == 1
    assert sami.get("/tickets/?status=resolved").context["page"].paginator.count == 0
    assert "Aucun ticket ne correspond" in page(sami.get("/tickets/?status=resolved"))
    assert sami.get("/tickets/?sort=oldest").status_code == 200


def test_creator_does_not_see_who_has_the_ticket_in_the_list(org, browser):
    ticket = send_to_it(org)
    services.claim_step(org.it_sami, ticket, ticket.steps.get().pk)
    assert "<bdi>Sami</bdi>" not in page(browser(org.store_boss).get("/tickets/"))
    assert "<bdi>Sami</bdi>" in page(browser(org.it_boss).get("/tickets/"))


def test_search_box(org, browser):
    ticket = send_to_it(org)
    sami = browser(org.it_sami)
    assert sami.get(f"/search/?q={ticket.public_id}")["Location"] == f"/tickets/{ticket.public_id}/"
    assert sami.get("/search/?q=printer")["Location"] == "/tickets/?search=printer"


def test_my_requests(org, browser):
    send_to_it(org, "Printer")
    response = browser(org.store_boss).get("/tickets/mine/")
    assert response.context["page"].paginator.count == 1
    assert "Informatique" in page(response)
    assert "Vous n'avez encore envoyé" in page(browser(org.hr_ana).get("/tickets/mine/"))


# --- Ticket page ------------------------------------------------------------


def test_handler_view_has_actions_and_names(org, browser):
    ticket = send_to_it(org)
    services.claim_step(org.it_sami, ticket, ticket.steps.get().pk)
    response = browser(org.it_boss).get(f"/tickets/{ticket.public_id}/")
    actions = response.context["step_actions"][0]
    assert actions["unclaim"] and actions["assign"] and actions["work"]
    assert not actions["claim"]
    assert org.it_sami in list(actions["assignees"])
    assert "Terminer cette étape" in page(response)


def test_creator_view_hides_people(org, browser):
    ticket = send_to_it(org)
    services.claim_step(org.it_sami, ticket, ticket.steps.get().pk)
    services.add_comment(org.it_sami, ticket, "Part ordered", internal=True)
    services.add_comment(org.it_sami, ticket, "We are on it")
    html = page(browser(org.store_boss).get(f"/tickets/{ticket.public_id}/"))
    assert "it_sami" not in html and "Part ordered" not in html
    assert "We are on it" in html and "L’équipe" in html or "L'équipe" in html
    assert "Terminer cette étape" not in html
    assert "par vous" in html  # the creator's own actions


def test_route_line(org, templates, browser):
    ticket = services.create_ticket(
        actor=org.hr_boss, title="New", template_key="onboarding", store=org.store
    )
    services.complete_step(
        org.hr_boss,
        ticket,
        ticket.steps.get(position=0).pk,
        data={"full_name": "Y", "job_title": "V", "start_date": "2027-01-04"},
    )
    route = browser(org.hr_boss).get(f"/tickets/{ticket.public_id}/").context["route"]
    assert [stop["state"] for stop in route] == ["done", "current", "pending", "pending"]
    assert route[3]["steps"][0].team == org.store


def test_outsiders_get_404(org, browser):
    ticket = send_to_it(org)
    assert browser(org.hr_ana).get(f"/tickets/{ticket.public_id}/").status_code == 404


def test_sent_back_reason_is_shown_to_the_creator(org, browser):
    ticket = send_to_it(org)
    services.send_back(org.it_sami, ticket, ticket.steps.get().pk, "Which printer model?")
    response = browser(org.store_boss).get(f"/tickets/{ticket.public_id}/")
    assert response.context["last_team_comment"].body == "Which printer model?"
    assert response.context["creator_actions"]["resubmit"]
    assert "Chez vous" in page(response)


# --- Actions ----------------------------------------------------------------


def act(client, ticket, action, **data):
    return client.post(f"/tickets/{ticket.public_id}/{action}/", data, follow=True)


def test_full_life_through_the_web(org, templates, browser):
    hr, it, store = browser(org.hr_boss), browser(org.it_sami), browser(org.store_boss)
    hr.post(
        "/tickets/new/",
        {"type": "onboarding", "title": "New: Lina", "store": "011", "description": "Jan 4"},
    )
    ticket = Ticket.objects.get(title="New: Lina")

    def step(position):
        return ticket.steps.get(position=position).pk

    act(
        hr,
        ticket,
        "complete",
        step=step(0),
        data_full_name="Lina",
        data_job_title="V",
        data_start_date="2027-01-04",
    )
    act(browser(org.it_boss), ticket, "assign", step=step(1), assignee="it_sami")
    act(
        it,
        ticket,
        "complete",
        step=step(1),
        data_work_email="lina@tradifoot.dz",
        comment="Mail ready",
    )
    act(hr, ticket, "send_back", step=step(2), reason="Wrong email")
    act(it, ticket, "complete", step=step(1), data_work_email="lina.k@tradifoot.dz")
    act(hr, ticket, "complete", step=step(2))
    act(store, ticket, "complete", step=step(3))
    ticket.refresh_from_db()
    assert ticket.status == "resolved"
    act(hr, ticket, "reopen", reason="Badge missing")
    act(store, ticket, "complete", step=step(3))
    response = act(hr, ticket, "confirm")
    ticket.refresh_from_db()
    assert ticket.status == "closed"
    assert "Ticket clôturé" in page(response)


def test_errors_come_back_as_messages(org, browser):
    ticket = send_to_it(org)
    step = ticket.steps.get().pk
    act(browser(org.it_sami), ticket, "claim", step=step)
    html = page(act(browser(org.it_boss), ticket, "claim", step=step))
    assert "Quelqu'un d'autre a déjà pris cette étape." in html
    html = page(act(browser(org.it_boss), ticket, "assign", step=step, assignee="nobody"))
    assert "Choisissez à qui attribuer." in html
    html = page(act(browser(org.it_sami), ticket, "send_back", step=step, reason=""))
    assert "obligatoire" in html


def test_stale_page_is_refused(org, browser):
    ticket = send_to_it(org)
    step = ticket.steps.get().pk
    services.claim_step(org.it_sami, ticket, step)  # someone acted meanwhile
    html = page(act(browser(org.it_boss), ticket, "unclaim", step=step, version=1))
    assert "Le ticket a changé" in html or "ticket changed" in html


def test_form_field_errors_are_listed(org, templates, browser):
    hr = browser(org.hr_boss)
    hr.post("/tickets/new/", {"type": "offboarding", "title": "Leaving"})
    ticket = Ticket.objects.get(title="Leaving")
    html = page(act(hr, ticket, "complete", step=ticket.steps.get(position=0).pk))
    assert "full_name" in html and "last_day" in html


def test_skip_cancel_resubmit_comment(org, templates, browser):
    from apps.workflows.models import WorkflowTemplate

    draft = WorkflowTemplate.objects.get(key="equipment-request").current_version().copy_as_draft()
    draft.steps.update(skippable=True)
    draft.publish()
    store = browser(org.store_boss)
    store.post(
        "/tickets/new/", {"requested_by": "Lina", "type": "equipment-request", "title": "Scanner"}
    )
    ticket = Ticket.objects.get(title="Scanner")
    act(browser(org.it_boss), ticket, "skip", step=ticket.steps.get(position=0).pk, reason="ok")
    assert ticket.steps.get(position=0).state == "skipped"

    act(
        browser(org.it_sami),
        ticket,
        "send_back",
        step=ticket.steps.get(position=1).pk,
        reason="Which model?",
    )
    act(store, ticket, "resubmit", comment="The blue one")
    act(store, ticket, "comment", body="Thanks")
    act(browser(org.it_sami), ticket, "comment", body="Note", internal="1")
    assert ticket.comments.filter(is_internal=True).count() == 1
    act(store, ticket, "cancel", reason="Not needed")
    ticket.refresh_from_db()
    assert ticket.status == "cancelled"


def test_unknown_action_and_safe_redirect(org, browser):
    ticket = send_to_it(org)
    sami = browser(org.it_sami)
    assert sami.post(f"/tickets/{ticket.public_id}/explode/").status_code == 404
    response = sami.post(
        f"/tickets/{ticket.public_id}/comment/", {"body": "x", "next": "//evil.example"}
    )
    assert response["Location"] == f"/tickets/{ticket.public_id}/"
    assert sami.get(f"/tickets/{ticket.public_id}/claim/").status_code == 405


# --- New ticket -------------------------------------------------------------


def test_new_general_ticket_in_parallel(org, browser):
    response = browser(org.store_boss).post(
        "/tickets/new/",
        {
            "requested_by": "Lina",
            "type": "general",
            "title": "Move shelves",
            "targets": ["team:IT", "team:HR", "user:"],
            "parallel": "1",
        },
    )
    ticket = Ticket.objects.get(title="Move shelves")
    assert response["Location"] == f"/tickets/{ticket.public_id}/"
    assert ticket.active_steps.count() == 2
    assert ticket.store == org.store


def test_new_ticket_errors_keep_what_was_typed(org, browser):
    response = browser(org.store_boss).post(
        "/tickets/new/",
        {"requested_by": "Lina", "type": "general", "title": "Printer", "description": "Paper jam"},
    )
    html = page(response)
    assert "Choisissez au moins un destinataire." in html
    assert 'value="Printer"' in html and "Paper jam" in html


def test_new_ticket_page(org, templates, browser):
    html = page(browser(org.store_boss).get("/tickets/new/"))
    # a store sees its own processes, not HR's arrival process
    assert "Création de compte Cegid" in html
    assert "Arrivée d'un employé" not in html
    assert "Informatique" in html
    hr_page = page(browser(org.hr_boss).get("/tickets/new/"))
    assert "Arrivée d'un employé" in hr_page and "Création de compte Cegid" not in hr_page
    clerk_page = page(browser(org.store_clerk).get("/tickets/new/"))
    assert "seul le responsable envoie" in clerk_page
    two_teams = page(browser(org.admin).get("/tickets/new/"))
    assert "Envoyer le ticket" in two_teams


def test_person_choice_for_people_in_two_teams(org, browser):
    from apps.accounts.models import Membership

    Membership.objects.create(user=org.hr_ana, team=org.it)
    html = page(browser(org.hr_ana).get("/tickets/new/"))
    assert 'name="creator_team"' in html


# --- Notifications ----------------------------------------------------------


def test_notifications_page(org, browser):
    send_to_it(org)
    sami = browser(org.it_sami)
    html = page(sami.get("/notifications/"))
    assert "attend Informatique" in html
    assert 'class="count" data-unread>1<' in html
    sami.post("/notifications/")
    assert org.it_sami.notifications.filter(is_read=False).count() == 0
    assert "Aucune notification" in page(browser(org.hr_ana).get("/notifications/"))


# --- Helpers ----------------------------------------------------------------


def test_read_targets_skips_unknown(org):
    targets = read_targets(["team:IT", "user:it_sami", "team:NOPE", "user:", "x:y", ""])
    assert [t.team or t.user for t in targets] == [org.it, org.it_sami]


def test_read_step_data():
    fields = [{"name": "ok", "type": "checkbox"}, {"name": "email", "type": "email"}]
    assert read_step_data(fields, {"data_ok": "on", "data_email": " a@b.dz "}) == {
        "ok": True,
        "email": "a@b.dz",
    }
    assert read_step_data(fields, {}) == {"ok": False, "email": ""}


def test_template_helpers(db):
    sami = User(username="s.benali", first_name="Sami", last_name="Benali")
    assert initials(sami) == "SB"
    assert initials(User(username="karim")) == "KA"
    assert initials(None) == ""
    assert 0 <= tint("IT") < 8 and tint("IT") == tint("IT")
    assert '<svg class="icon"' in icon("bell")
    assert ago(timezone.now()) == "à l'instant"
    assert ago(timezone.now() - timedelta(minutes=12)) == "il y a 12 min"


def test_size_filter():
    from apps.web.templatetags.web import size

    assert size(15) == "1 Ko"
    assert size(11_600) == "11 Ko"
    assert size(1_468_006) == "1,4 Mo"


def test_store_manager_is_only_offered_departments(org):
    from apps.accounts.models import Team

    Team.objects.create(code="024", name="Clarks Oran", kind=Team.Kind.STORE)
    store_page = Client()
    store_page.force_login(org.store_boss)
    html = page(store_page.get("/tickets/new/"))
    assert "Informatique" in html
    assert 'value="team:024"' not in html and 'name="targets"><option' not in html
    assert "les tickets vont aux services" in html

    hr_page = Client()
    hr_page.force_login(org.hr_ana)
    assert 'value="team:024"' in page(hr_page.get("/tickets/new/"))

    refused = page(
        store_page.post(
            "/tickets/new/",
            {"requested_by": "Lina", "type": "general", "title": "x", "targets": ["team:024"]},
        )
    )
    assert "Un magasin ne peut envoyer des tickets qu'aux services" in refused


def test_route_follows_the_order_of_the_clicks(org):
    """The page sends the chosen teams in click order; the route keeps that order."""
    client = Client()
    client.force_login(org.store_boss)
    client.post(
        "/tickets/new/",
        {
            "requested_by": "Lina",
            "type": "general",
            "title": "Order",
            "targets": ["team:IT", "team:HR"],
            "parallel": "0",
        },
    )
    ticket = org.store_boss.created_tickets.get(title="Order")
    assert [s.team.code for s in ticket.steps.order_by("position")] == ["IT", "HR"]


def test_store_manager_has_no_store_field(org):
    client = Client()
    client.force_login(org.store_boss)
    html = page(client.get("/tickets/new/"))
    assert 'name="store"' not in html
    assert 'id="chosen-targets"' in html and "targets.js" in html
    client.post(
        "/tickets/new/",
        {"requested_by": "Lina", "type": "general", "title": "Mine", "targets": ["team:IT"]},
    )
    assert org.store_boss.created_tickets.get(title="Mine").store == org.store  # his own store

    hr = Client()
    hr.force_login(org.hr_ana)
    assert 'name="store"' in page(hr.get("/tickets/new/"))


def test_icons_drop_signature_blocks_added_by_copy_tools(tmp_path, monkeypatch):
    from apps.web.templatetags import web

    signed = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        'xmlns:c2pa="http://c2pa.org/manifest"> <path d="M1 1"/> '
        "<metadata><c2pa:manifest>AAAA</c2pa:manifest></metadata></svg>"
    )
    (tmp_path / "signed.svg").write_text(signed)
    monkeypatch.setattr(web, "ICONS", tmp_path)
    web._svg.cache_clear()
    html = web.icon("signed")
    web._svg.cache_clear()
    assert "c2pa" not in html and "metadata" not in html and '<path d="M1 1"/>' in html
