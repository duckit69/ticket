"""The TV board's two columns and time marks, and the sign-in page's language switch."""

from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from apps.tickets import services
from apps.tickets.board import MAX_LABELS_PER_COLUMN, short_duration
from apps.tickets.models import TicketStep
from apps.tickets.services import Target


@pytest.fixture
def tv(org):
    browser = Client()
    browser.force_login(org.it_tv)
    return browser


def send_to_it(org, title="Till frozen"):
    return services.create_ticket(
        actor=org.store_boss, requested_by="Lina Benali", title=title, targets=[Target(team=org.it)]
    )


def test_tickets_split_into_to_take_and_in_progress(org, tv):
    send_to_it(org, "Printer")
    taken = send_to_it(org, "Scanner")
    services.claim_step(org.it_sami, taken, taken.steps.get().pk)

    context = tv.get("/board/IT/").context
    assert [row["title"] for row in context["to_take"]] == ["Printer"]
    assert [row["title"] for row in context["in_progress"]] == ["Scanner"]
    assert context["in_progress"][0]["claimed_by"] == "Sami"


def test_new_and_late_marks(org, tv):
    fresh = send_to_it(org, "Fresh")
    old = send_to_it(org, "Old")
    TicketStep.objects.filter(ticket=old).update(activated_at=timezone.now() - timedelta(days=2))

    rows = {row["title"]: row for row in tv.get("/board/IT/").context["to_take"]}
    assert rows["Fresh"]["new"] and not rows["Fresh"]["late"]
    assert rows["Old"]["late"] and not rows["Old"]["new"]
    assert rows["Old"]["waited"] == "2 j"
    page = tv.get("/board/IT/").content.decode()
    assert 'class="row late"' in page and 'class="new"' in page
    assert fresh.public_id in page


def test_extra_tickets_are_counted_not_shown(org, tv):
    for i in range(MAX_LABELS_PER_COLUMN + 2):
        send_to_it(org, f"T{i}")
    response = tv.get("/board/IT/")
    assert len(response.context["to_take"]) == MAX_LABELS_PER_COLUMN
    assert response.context["to_take_count"] == MAX_LABELS_PER_COLUMN + 2
    assert "et 2 autres" in response.content.decode()


def test_confidential_titles_are_hidden_on_the_tv(org, templates):
    services.create_ticket(actor=org.hr_boss, title="Leaving: Yacine", template_key="offboarding")
    browser = Client()
    browser.force_login(org.hr_boss)
    page = browser.get("/board/HR/").content.decode()
    assert "Leaving: Yacine" not in page
    assert "Ticket confidentiel" in page


def test_empty_board_says_what_will_happen(org, tv):
    page = tv.get("/board/IT/").content.decode()
    assert "Rien à prendre" in page
    assert "Personne ne traite" in page


@pytest.mark.parametrize(
    "minutes, text",
    [(0, "0 min"), (59, "59 min"), (60, "1 h 00"), (185, "3 h 05"), (1440, "1 j"), (4000, "2 j")],
)
def test_short_duration(minutes, text):
    assert short_duration(minutes) == text


def test_login_language_switch(db):
    browser = Client()
    assert "Connexion" in browser.get("/accounts/login/").content.decode()
    arabic = browser.get("/accounts/login/", {"lang": "ar"})
    page = arabic.content.decode()
    assert 'dir="rtl"' in page and "تسجيل الدخول" in page
    assert arabic.cookies["django_language"].value == "ar"
    # the choice is remembered
    assert "تسجيل الدخول" in browser.get("/accounts/login/").content.decode()
    english = browser.get("/accounts/login/", {"lang": "en", "next": "/board/IT/"})
    assert 'value="/board/IT/"' in english.content.decode()


def test_login_error_message(org):
    page = (
        Client()
        .post("/accounts/login/", {"username": "it_sami", "password": "wrong"})
        .content.decode()
    )
    assert "Vérifiez les deux" in page
    assert 'value="it_sami"' in page  # the username is kept


def test_login_then_board(org):
    browser = Client()
    response = browser.post(
        "/accounts/login/?next=/board/IT/",
        {"username": "it_tv", "password": "pw-123456!", "next": "/board/IT/"},
    )
    assert response.status_code == 302 and response["Location"] == "/board/IT/"


def test_arabic_board_uses_arabic_commas(org, tv):
    send_to_it(org)
    page = tv.get("/board/IT/", {"lang": "ar"}).content.decode()
    assert "</bdi>، <bdi>" in page
    assert "</bdi>, <bdi>" in tv.get("/board/IT/").content.decode()
