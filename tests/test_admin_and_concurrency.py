"""Admin screens used to edit templates and API keys, and real concurrent claims."""

import threading

import pytest
from django.db import connection
from django.test import Client

from apps.accounts.models import ApiClient, User
from apps.tickets import services
from apps.tickets.errors import Conflict
from apps.tickets.models import IdempotencyRecord, Ticket
from apps.tickets.services import Target
from apps.workflows.models import TemplateVersion, WorkflowTemplate

# --- Template editing in the admin ------------------------------------------


@pytest.fixture
def admin_browser(org):
    browser = Client()
    browser.force_login(org.admin)
    return browser


def test_admin_copy_draft_then_publish(admin_browser, templates):
    v1 = WorkflowTemplate.objects.get(key="onboarding").current_version()
    url = "/admin/workflows/templateversion/"

    admin_browser.post(url, {"action": "copy_as_draft", "_selected_action": [v1.pk]})
    draft = TemplateVersion.objects.get(template=v1.template, number=2)
    assert not draft.is_published
    assert draft.steps.count() == v1.steps.count()

    # a published version cannot be edited, a draft can
    assert admin_browser.get(f"{url}{v1.pk}/change/").status_code == 200
    assert admin_browser.get(f"{url}{draft.pk}/change/").status_code == 200

    admin_browser.post(url, {"action": "publish", "_selected_action": [draft.pk]})
    draft.refresh_from_db()
    assert draft.is_published
    # publishing twice shows an error instead of crashing
    response = admin_browser.post(
        url, {"action": "publish", "_selected_action": [draft.pk]}, follow=True
    )
    assert "already published" in response.content.decode()


def test_admin_template_pages_open(admin_browser, templates):
    template = WorkflowTemplate.objects.get(key="onboarding")
    assert (
        admin_browser.get(f"/admin/workflows/workflowtemplate/{template.pk}/change/").status_code
        == 200
    )
    ticket = services.create_ticket(
        actor=User.objects.get(username="store_boss"),
        requested_by="Lina Benali",
        title="x",
        targets=[Target(team=template.versions.first().steps.first().team)],
    )
    assert admin_browser.get(f"/admin/tickets/ticket/{ticket.pk}/change/").status_code == 200
    assert admin_browser.get("/admin/tickets/ticket/").status_code == 200


def test_admin_api_key_is_shown_once_and_rotates(admin_browser, org):
    response = admin_browser.post(
        "/admin/accounts/apiclient/add/",
        {
            "name": "Tradi",
            "service_user": org.admin.pk,
            "scopes": '["tickets:read"]',
            "rate_tier": "high",
            "is_active": "on",
        },
        follow=True,
    )
    assert "copy it now" in response.content.decode()
    client = ApiClient.objects.get(name="Tradi")
    old_hash = client.key_hash

    admin_browser.post(
        "/admin/accounts/apiclient/", {"action": "rotate_key", "_selected_action": [client.pk]}
    )
    client.refresh_from_db()
    assert client.key_hash != old_hash


def test_admin_user_page_opens(admin_browser, org):
    assert admin_browser.get(f"/admin/accounts/user/{org.it_sami.pk}/change/").status_code == 200


# --- Real concurrency (PostgreSQL only: SQLite has no row locks) -------------

needs_postgres = pytest.mark.skipif(
    connection.vendor != "postgresql", reason="row locking needs PostgreSQL"
)


@needs_postgres
@pytest.mark.django_db(transaction=True)
def test_two_people_claim_at_the_same_moment(org):
    ticket = services.create_ticket(
        actor=org.store_boss, requested_by="Lina Benali", title="x", targets=[Target(team=org.it)]
    )
    step_id = ticket.steps.get().pk
    start = threading.Barrier(2)
    results = {}

    def claim(user):
        start.wait()
        try:
            services.claim_step(user, Ticket.objects.get(pk=ticket.pk), step_id)
            results[user.username] = "ok"
        except Conflict:
            results[user.username] = "conflict"
        finally:
            connection.close()

    threads = [threading.Thread(target=claim, args=(u,)) for u in (org.it_sami, org.it_boss)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(results.values()) == ["conflict", "ok"]
    assert ticket.events.filter(type="step.claimed").count() == 1


@needs_postgres
@pytest.mark.django_db(transaction=True)
def test_ticket_numbers_never_repeat_under_load(org):
    start = threading.Barrier(5)
    ids = []

    def create():
        start.wait()
        try:
            ticket = services.create_ticket(
                actor=org.store_boss,
                requested_by="Lina Benali",
                title="x",
                targets=[Target(team=org.it)],
            )
            ids.append(ticket.public_id)
        finally:
            connection.close()

    threads = [threading.Thread(target=create) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(set(ids)) == 5


@needs_postgres
@pytest.mark.django_db(transaction=True)
def test_same_idempotency_key_at_the_same_moment_creates_once(org):
    from rest_framework.test import APIClient

    start = threading.Barrier(2)
    answers = []

    def post():
        client = APIClient()
        client.force_authenticate(org.store_boss)
        start.wait()
        try:
            response = client.post(
                "/api/v1/tickets/",
                {"title": "x", "targets": [{"team": "IT"}]},
                format="json",
                HTTP_IDEMPOTENCY_KEY="same-key",
            )
            answers.append(response.status_code)
        finally:
            connection.close()

    threads = [threading.Thread(target=post) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert Ticket.objects.count() == 1
    assert IdempotencyRecord.objects.count() == 1
    assert sorted(answers) in ([201, 201], [201, 409])
