"""What other apps and screens rely on: API keys, scopes, rate limits, events feed, boards."""

from pathlib import Path

import pytest
from django.core.management import call_command
from django.test import Client, override_settings
from rest_framework.test import APIClient

from apps.accounts.models import ApiClient, Membership, Team, User
from apps.notifications.models import Notification
from apps.tickets import services
from apps.tickets.services import Target


def key_client(key):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Api-Key {key}")
    return client


@pytest.fixture
def wall_app(org):
    """The executive wall reads tickets as a service account that is a super admin."""
    service_user = User.objects.create_user("svc_wall", is_superuser=True)
    client = ApiClient(
        name="Executive wall", service_user=service_user, scopes=["tickets:read", "events:read"]
    )
    key = client.issue_key()
    client.save()
    return client, key


# --- API keys ---------------------------------------------------------------


def test_api_key_reads_but_cannot_write_without_scope(org, wall_app):
    _, key = wall_app
    client = key_client(key)
    assert client.get("/api/v1/tickets/").status_code == 200
    response = client.post("/api/v1/tickets/", {"title": "x"}, format="json")
    assert response.status_code == 403


def test_bad_or_disabled_keys_are_refused(org, wall_app):
    record, key = wall_app
    assert key_client("nope.nope").get("/api/v1/tickets/").status_code == 401
    assert key_client(key + "x").get("/api/v1/tickets/").status_code == 401
    record.is_active = False
    record.save()
    assert key_client(key).get("/api/v1/tickets/").status_code == 401


def test_disabled_service_user_is_refused(org, wall_app):
    record, key = wall_app
    record.service_user.is_active = False
    record.service_user.save()
    assert key_client(key).get("/api/v1/tickets/").status_code == 401


def test_key_is_stored_hashed_and_use_is_recorded(org, wall_app):
    record, key = wall_app
    assert key.split(".")[1] not in record.key_hash
    key_client(key).get("/api/v1/tickets/")
    record.refresh_from_db()
    assert record.last_used_at is not None


def test_write_scope_creates_as_service_user(org):
    hr_app = User.objects.create_user("svc_hr")
    Membership.objects.create(user=hr_app, team=org.hr)
    client = ApiClient(name="HR app", service_user=hr_app, scopes=["tickets:write"])
    key = client.issue_key()
    client.save()
    response = key_client(key).post(
        "/api/v1/tickets/", {"title": "From HR app", "targets": [{"team": "IT"}]}, format="json"
    )
    assert response.status_code == 201
    assert response.data["creator"]["username"] == "svc_hr"


# --- JWT --------------------------------------------------------------------


def test_jwt_login(org):
    client = APIClient()
    tokens = client.post(
        "/api/v1/auth/token/", {"username": "it_sami", "password": "pw-123456!"}, format="json"
    ).data
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
    assert client.get("/api/v1/me/").data["username"] == "it_sami"
    refreshed = client.post(
        "/api/v1/auth/token/refresh/", {"refresh": tokens["refresh"]}, format="json"
    )
    assert "access" in refreshed.data


# --- Rate limits ------------------------------------------------------------


@override_settings(RATE_TIERS={"standard": "3/min", "high": "100/min", "unlimited": None})
def test_rate_limit_by_tier(org, api):
    client = api(org.it_sami)
    codes = [client.get("/api/v1/me/").status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    limited = client.get("/api/v1/me/")
    assert limited.data["error"]["code"] == "throttled"
    assert "Retry-After" in limited

    org.it_boss.rate_tier = "unlimited"
    org.it_boss.save()
    boss = api(org.it_boss)
    assert all(boss.get("/api/v1/me/").status_code == 200 for _ in range(10))


@override_settings(RATE_TIERS={"standard": "2/min", "high": "100/min", "unlimited": None})
def test_rate_limit_for_api_keys(org, wall_app):
    record, key = wall_app
    client = key_client(key)
    assert [client.get("/api/v1/teams/").status_code for _ in range(3)] == [200, 200, 429]
    record.rate_tier = "high"
    record.save()
    assert client.get("/api/v1/teams/").status_code == 200


@override_settings(RATE_ANONYMOUS="2/min")
def test_login_is_rate_limited_against_password_guessing(db):
    client = APIClient()
    wrong = {"username": "x", "password": "guess"}
    codes = [client.post("/api/v1/auth/token/", wrong, format="json").status_code for _ in range(3)]
    assert codes == [401, 401, 429]


# --- Event feed -------------------------------------------------------------


def test_event_feed_with_cursor(org, wall_app):
    _, key = wall_app
    services.create_ticket(
        actor=org.store_boss, requested_by="Lina Benali", title="A", targets=[Target(team=org.it)]
    )
    client = key_client(key)

    page = client.get("/api/v1/events/", {"limit": 1}).data
    assert [e["type"] for e in page["results"]] == ["ticket.created"]
    rest = client.get("/api/v1/events/", {"after": page["next_after"]}).data
    assert [e["type"] for e in rest["results"]] == ["step.activated"]
    empty = client.get("/api/v1/events/", {"after": rest["next_after"]}).data
    assert empty == {"results": [], "next_after": rest["next_after"]}
    assert client.get("/api/v1/events/", {"after": "x"}).status_code == 400


def test_event_feed_needs_scope_or_super_admin(org, api):
    assert api(org.it_boss).get("/api/v1/events/").status_code == 403
    assert api(org.admin).get("/api/v1/events/").status_code == 200
    reader = User.objects.create_user("svc_reader", is_superuser=True)
    client = ApiClient(name="r", service_user=reader, scopes=["tickets:read"])
    key = client.issue_key()
    client.save()
    assert key_client(key).get("/api/v1/events/").status_code == 403


# --- Notifications ----------------------------------------------------------


def test_team_is_notified_and_creator_asked_to_confirm(org, api):
    ticket = services.create_ticket(
        actor=org.store_boss, requested_by="Lina Benali", title="A", targets=[Target(team=org.it)]
    )
    sami = api(org.it_sami)
    inbox = sami.get("/api/v1/notifications/").data
    assert inbox["count"] == 1
    assert inbox["results"][0]["ticket"] == ticket.public_id
    assert not Notification.objects.filter(user=org.it_tv).exists()  # viewers are not pinged

    services.complete_step(org.it_sami, ticket, ticket.steps.get().pk)
    creator = api(org.store_boss)
    unread = creator.get("/api/v1/notifications/", {"unread": "true"}).data
    assert unread["results"][0]["type"] == "ticket.resolved"
    assert "confirm" in unread["results"][0]["message"].lower()

    note_id = unread["results"][0]["id"]
    assert creator.post(f"/api/v1/notifications/{note_id}/read/").data == {"marked_read": 1}
    assert creator.post("/api/v1/notifications/read-all/").data == {"marked_read": 0}
    assert creator.get("/api/v1/me/").data["unread_notifications"] == 0


def test_notification_text_follows_language(org, api):
    services.create_ticket(
        actor=org.store_boss, requested_by="Lina Benali", title="A", targets=[Target(team=org.it)]
    )
    english = api(org.it_sami).get("/api/v1/notifications/", HTTP_ACCEPT_LANGUAGE="en").data
    assert "is waiting for Informatique" in english["results"][0]["message"]


def test_comment_notifies_creator_and_assignee(org):
    ticket = services.create_ticket(
        actor=org.store_boss, requested_by="Lina Benali", title="A", targets=[Target(team=org.it)]
    )
    services.claim_step(org.it_sami, ticket, ticket.steps.get().pk)
    services.add_comment(org.store_boss, ticket, "Any news?")
    assert Notification.objects.filter(user=org.it_sami, event__type="ticket.commented").exists()
    services.add_comment(org.it_sami, ticket, "Part ordered", internal=True)
    assert not Notification.objects.filter(
        user=org.store_boss, event__type="ticket.commented"
    ).exists()


def test_assigned_person_and_sent_back_creator_are_notified(org):
    ticket = services.create_ticket(
        actor=org.store_boss, requested_by="Lina Benali", title="A", targets=[Target(team=org.it)]
    )
    step = ticket.steps.get()
    services.assign_step(org.it_boss, ticket, step.pk, org.it_sami)
    assert Notification.objects.filter(user=org.it_sami, event__type="step.assigned").exists()
    services.send_back(org.it_sami, ticket, step.pk, "More details please")
    assert Notification.objects.filter(user=org.store_boss, event__type="ticket.sent_back").exists()


# --- Boards (department TVs) ------------------------------------------------


def test_board_api(org, api, templates):
    services.create_ticket(
        actor=org.store_boss,
        requested_by="Lina Benali",
        title="Till frozen",
        targets=[Target(team=org.it)],
    )
    services.create_ticket(actor=org.hr_boss, title="Secret", template_key="offboarding")
    board = api(org.it_tv).get("/api/v1/boards/IT/").data
    assert board["waiting"] == 1 and board["in_progress"] == 0
    assert board["steps"][0]["title"] == "Till frozen"
    assert api(org.hr_ana).get("/api/v1/boards/IT/").status_code == 404

    hr_board = api(org.hr_boss).get("/api/v1/boards/HR/").data
    assert hr_board["steps"][0]["title"] is None  # confidential titles are hidden on TVs
    assert hr_board["steps"][0]["confidential"] is True


def test_board_page_in_arabic(org):
    services.create_ticket(
        actor=org.store_boss,
        requested_by="Lina Benali",
        title="Till frozen",
        targets=[Target(team=org.it)],
    )
    browser = Client()
    assert browser.get("/board/IT/").status_code == 302  # login first
    browser.force_login(org.it_tv)
    page = browser.get("/board/IT/", {"lang": "ar"})
    assert page.status_code == 200
    assert 'dir="rtl"' in page.content.decode()
    assert "Till frozen" in page.content.decode()
    assert browser.get("/board/IT/", {"lang": "xx"}).status_code == 200
    browser.force_login(org.hr_ana)
    assert browser.get("/board/IT/").status_code == 404


# --- Ops --------------------------------------------------------------------


def test_health(db):
    assert Client().get("/healthz").json() == {"status": "ok"}


def test_import_org(db, tmp_path: Path):
    teams = tmp_path / "teams.csv"
    teams.write_text("code,name,kind\nHR,RH,department\n022,Clarks Oran,store\n")
    people = tmp_path / "people.csv"
    people.write_text(
        "username,first_name,last_name,email,team_code,role\n"
        "k.amar,Karim,Amar,k@x.dz,022,manager\n"
        "k.amar,Karim,Amar,k@x.dz,HR,member\n"
    )
    call_command("import_org", teams=teams, people=people, verbosity=0)
    call_command("import_org", teams=teams, people=people, verbosity=0)  # runs twice safely
    assert Team.objects.get(code="022").is_store
    user = User.objects.get(username="k.amar")
    assert not user.has_usable_password()
    assert sorted(user.memberships.values_list("role", flat=True)) == ["manager", "member"]


def test_close_command(org):
    ticket = services.create_ticket(
        actor=org.store_boss, requested_by="Lina Benali", title="A", targets=[Target(team=org.it)]
    )
    services.complete_step(org.it_sami, ticket, ticket.steps.get().pk)
    call_command("close_resolved_tickets", days=0, verbosity=0)
    ticket.refresh_from_db()
    assert ticket.status == "closed"


# --- Languages (needs `python manage.py compilemessages`) -------------------


def test_french_is_the_default_language(org, api):
    services.create_ticket(
        actor=org.store_boss, requested_by="Lina Benali", title="A", targets=[Target(team=org.it)]
    )
    inbox = api(org.it_sami).get("/api/v1/notifications/").data
    assert inbox["results"][0]["message"].endswith("attend Informatique.")


def test_arabic_board_labels(org):
    browser = Client()
    browser.force_login(org.it_tv)
    page = browser.get("/board/IT/", {"lang": "ar"}).content.decode()
    assert "لا شيء للأخذ" in page
