"""Priority, saved replies, FAQ, statistics and the process editor."""

import json

import pytest
from django.test import Client
from django.urls import reverse

from apps.helpdesk.models import FaqArticle, SavedReply
from apps.notifications.models import Notification
from apps.tickets import services
from apps.tickets.errors import InvalidData, NotAllowed
from apps.tickets.models import TicketEvent
from apps.tickets.services import Target
from apps.workflows.models import WorkflowTemplate


def signed_in(user) -> Client:
    client = Client()
    client.force_login(user)
    return client


def send(org, title="Caisse bloquée", priority="normal"):
    return services.create_ticket(
        actor=org.store_boss,
        requested_by="Lina",
        title=title,
        targets=[Target(team=org.it)],
        priority=priority,
    )


# --- Priority -------------------------------------------------------------------


def test_a_ticket_is_normal_unless_the_sender_says_urgent(org):
    assert send(org).priority == "normal"
    assert send(org, priority="urgent").priority == "urgent"
    with pytest.raises(InvalidData):
        send(org, priority="tomorrow")


def test_creator_or_the_team_working_on_it_may_change_priority(org):
    ticket = send(org)
    services.set_priority(org.store_boss, ticket, "low")
    services.set_priority(org.it_sami, ticket, "urgent")
    ticket.refresh_from_db()
    assert ticket.priority == "urgent"
    for stranger in (org.hr_boss, org.outsider, org.it_tv):
        with pytest.raises(NotAllowed):
            services.set_priority(stranger, ticket, "low")
    changes = ticket.events.filter(type=TicketEvent.Type.PRIORITY_CHANGED)
    assert [e.payload["after"] for e in changes] == ["low", "urgent"]


def test_marking_urgent_tells_the_team(org):
    ticket = send(org)
    Notification.objects.all().delete()
    services.set_priority(org.store_boss, ticket, "urgent")
    told = set(Notification.objects.values_list("user__username", flat=True))
    assert {"it_boss", "it_sami"} <= told
    assert "store_boss" not in told


def test_urgent_tickets_come_first_on_the_board_and_tv(org):
    send(org, title="Old normal")
    send(org, title="New urgent", priority="urgent")
    html = signed_in(org.it_sami).get(reverse("web:board")).content.decode()
    assert html.index("New urgent") < html.index("Old normal")
    tv = signed_in(org.it_tv).get(reverse("board", args=["IT"])).content.decode()
    assert tv.index("New urgent") < tv.index("Old normal")
    assert "urgent-mark" in tv


def test_priority_from_the_web_form_and_the_api(org, api):
    client = signed_in(org.store_boss)
    client.post(
        reverse("web:new"),
        {
            "type": "general",
            "title": "TPE en panne",
            "requested_by": "Lina",
            "targets": ["team:IT"],
            "priority": "urgent",
        },
    )
    ticket = org.store_boss.created_tickets.get(title="TPE en panne")
    assert ticket.priority == "urgent"
    url = f"/api/v1/tickets/{ticket.public_id}/priority/"
    answer = api(org.it_sami).post(url, {"priority": "low"}, format="json")
    assert answer.status_code == 200 and answer.json()["priority"] == "low"
    listed = api(org.it_sami).get("/api/v1/tickets/?priority=low").json()
    assert [t["public_id"] for t in listed["results"]] == [ticket.public_id]


# --- Saved replies ------------------------------------------------------------------


def test_a_manager_writes_saved_replies_and_the_team_inserts_them(org):
    boss = signed_in(org.it_boss)
    answer = boss.post(
        reverse("web:tool-new", args=["replies"]),
        {"team": org.it.pk, "title": "Redémarrer", "body": "Bonjour {requester}, redémarrez."},
    )
    assert answer.status_code == 302
    reply = SavedReply.objects.get()
    assert reply.team == org.it and reply.updated_by == org.it_boss

    ticket = send(org)
    page = signed_in(org.it_sami).get(reverse("web:ticket", args=[ticket.public_id]))
    assert "Redémarrer" in page.content.decode()
    creator_page = signed_in(org.store_boss).get(reverse("web:ticket", args=[ticket.public_id]))
    assert "Redémarrer" not in creator_page.content.decode()


def test_only_department_managers_edit_tools_and_only_their_own(org):
    hr_reply = SavedReply.objects.create(team=org.hr, title="RH", body="x")
    for user in (org.it_sami, org.store_boss, org.outsider):
        assert signed_in(user).get(reverse("web:tools", args=["replies"])).status_code == 403
    it_boss = signed_in(org.it_boss)
    assert it_boss.get(reverse("web:tool", args=["replies", hr_reply.pk])).status_code == 404
    answer = it_boss.post(
        reverse("web:tool-new", args=["replies"]), {"team": org.hr.pk, "title": "x", "body": "y"}
    )
    assert answer.status_code == 200  # HR is not a choice for the IT manager
    assert SavedReply.objects.count() == 1
    assert it_boss.get(reverse("web:tools", args=["nothing"])).status_code == 404


# --- FAQ ------------------------------------------------------------------------------


def test_stores_search_the_faq_and_say_if_it_helped(org):
    article = FaqArticle.objects.create(
        team=org.it, question="Caisse bloquée : que faire ?", answer="Redémarrez.", keywords="TPE"
    )
    FaqArticle.objects.create(team=org.it, question="Brouillon", answer="-", is_published=False)
    store = signed_in(org.store_boss)
    page = store.get(reverse("web:faq"), {"q": "caisse bloquee"}).content.decode()
    assert "Caisse bloquée" in page and "Brouillon" not in page
    assert "Caisse" not in store.get(reverse("web:faq"), {"q": "imprimante"}).content.decode()

    store.get(reverse("web:faq-article", args=[article.pk]))
    store.post(reverse("web:faq-solved", args=[article.pk]))
    article.refresh_from_db()
    assert (article.views, article.solved) == (1, 1)

    new_page = store.get(reverse("web:new")).content.decode()
    assert 'id="faq-data"' in new_page and "Caisse bloqu" in new_page


# --- Statistics ----------------------------------------------------------------------------


def test_statistics_for_department_managers(org):
    send(org, priority="urgent")
    ticket = send(org)
    services.claim_step(org.it_sami, ticket, ticket.steps.get().pk)
    services.complete_step(org.it_sami, ticket, ticket.steps.get().pk)
    page = signed_in(org.it_boss).get(reverse("web:stats"), {"days": 7})
    assert page.status_code == 200
    numbers = page.context
    assert numbers["totals"]["tickets"] == 2
    assert numbers["totals"]["urgent"] == 1
    it_row = numbers["departments"][0]
    assert (it_row["received"], it_row["finished"], it_row["open"]) == (2, 1, 1)
    assert numbers["stores"][0]["store"] == org.store and numbers["stores"][0]["count"] == 2
    for user in (org.it_sami, org.store_boss):
        assert signed_in(user).get(reverse("web:stats")).status_code == 403


# --- Process editor ------------------------------------------------------------------------------


def _editor_post(client, url, *, steps, request_fields=(), publish=True, **extra):
    data = {
        "name": "Clé de caisse",
        "description": "",
        "started_by": "anyone",
        "owner": "IT",
        "is_active": "on",
        "steps": json.dumps(steps),
        "request_fields": json.dumps(list(request_fields)),
        **extra,
    }
    if publish:
        data["publish"] = "1"
    return client.post(url, data)


def test_a_manager_creates_a_process_and_stores_can_send_it(org):
    boss = signed_in(org.it_boss)
    answer = _editor_post(
        boss,
        reverse("web:workflow-new"),
        steps=[
            {
                "name": "Préparer la clé",
                "target": "team:IT",
                "fields": [{"label": "Numéro de série", "type": "text", "required": True}],
            },
            {"name": "Valider", "target": "team:HR", "with_previous": True},
            {"name": "Recevoir", "target": "store"},
        ],
        request_fields=[
            {"label": "Caisse", "type": "choice", "choices": ["1", "2"], "required": True}
        ],
    )
    assert answer.status_code == 302
    template = WorkflowTemplate.objects.get(name="Clé de caisse")
    assert template.key == "cle-de-caisse" and template.owner_team == org.it
    version = template.current_version()
    steps = list(version.steps.values_list("position", "name", "goes_to_ticket_store"))
    assert steps == [(0, "Préparer la clé", False), (0, "Valider", False), (1, "Recevoir", True)]
    assert version.steps.first().fields[0]["name"] == "numero_de_serie"
    assert version.request_fields[0]["choices"] == ["1", "2"]

    ticket = services.create_ticket(
        actor=org.store_boss,
        requested_by="Lina",
        title="",
        template_key=template.key,
        request_data={"caisse": "2"},
    )
    assert ticket.steps.filter(position=0).count() == 2


def test_editing_makes_a_draft_until_published(org, templates):
    template = WorkflowTemplate.objects.get(key="equipment-request")
    assert template.owner_team == org.it
    boss = signed_in(org.it_boss)
    url = reverse("web:workflow", args=[template.key])
    assert boss.get(url).status_code == 200
    steps = [{"name": "Tout faire", "target": "team:IT"}]
    _editor_post(boss, url, steps=steps, publish=False, name=template.name)
    assert template.current_version().number == 1  # the draft is not used yet
    assert template.versions.filter(published_at__isnull=True).count() == 1
    _editor_post(boss, url, steps=steps, name=template.name)
    current = template.current_version()
    assert current.number == 2 and list(current.steps.values_list("name", flat=True)) == [
        "Tout faire"
    ]
    # publishing again with no change keeps version 2
    _editor_post(boss, url, steps=steps, name=template.name)
    assert template.current_version().number == 2
    assert not template.versions.filter(published_at__isnull=True).exists()


def test_process_rules(org, templates):
    hr_process = WorkflowTemplate.objects.get(key="onboarding")
    it_boss = signed_in(org.it_boss)
    assert it_boss.get(reverse("web:workflow", args=[hr_process.key])).status_code == 403
    assert signed_in(org.it_sami).get(reverse("web:workflows")).status_code == 403
    assert signed_in(org.store_boss).get(reverse("web:workflow-new")).status_code == 403

    url = reverse("web:workflow-new")
    for steps, fields in (
        ([], []),
        ([{"name": "x", "target": ""}], []),
        ([{"name": "x", "target": "team:IT", "fields": [{"label": "Password"}]}], []),
        ([{"name": "x", "target": "team:IT"}], [{"label": "Choix", "type": "choice"}]),
    ):
        answer = _editor_post(it_boss, url, steps=steps, request_fields=fields)
        assert answer.status_code == 200, steps
    assert not WorkflowTemplate.objects.filter(name="Clé de caisse").exists()


def test_management_menu_only_for_department_managers(org):
    assert (
        "web/manage/workflows"
        not in signed_in(org.it_sami).get(reverse("web:board")).content.decode()
    )
    menu = signed_in(org.it_boss).get(reverse("web:board")).content.decode()
    assert reverse("web:workflows") in menu and reverse("web:stats") in menu
    store_menu = signed_in(org.store_boss).get(reverse("web:my-requests")).content.decode()
    assert reverse("web:stats") not in store_menu and reverse("web:faq") in store_menu
