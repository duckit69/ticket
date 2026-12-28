"""Live updates: every page asks /live/ "anything new?" and refreshes its live parts."""

from django.test import Client
from django.urls import reverse

from apps.tickets import services
from apps.tickets.models import TicketEvent
from apps.tickets.services import Target

LIVE = "/live/"


def signed_in(user) -> Client:
    client = Client()
    client.force_login(user)
    return client


def send(org, title="Caisse bloquée"):
    return services.create_ticket(
        actor=org.store_boss, requested_by="Lina", title=title, targets=[Target(team=org.it)]
    )


def test_live_answers_newest_event_unread_and_newest_note(org):
    sami = signed_in(org.it_sami)
    before = sami.get(LIVE).json()
    assert before["unread"] == 0 and before["note"] is None

    ticket = send(org)
    after = sami.get(LIVE).json()
    assert after["event"] == TicketEvent.objects.latest("id").id > before["event"]
    assert after["unread"] >= 1
    assert ticket.public_id in after["note"]["text"]
    assert after["note"]["url"] == reverse("web:ticket", args=[ticket.public_id])
    assert sami.get(LIVE)["Cache-Control"] == "no-store"


def test_live_needs_a_sign_in_and_works_for_tv(org):
    assert Client().get(LIVE).status_code == 302
    assert signed_in(org.it_tv).get(LIVE).status_code == 200


def test_pages_say_where_live_updates_start_and_what_to_refresh(org):
    ticket = send(org)
    boss = signed_in(org.it_boss)
    latest = TicketEvent.objects.latest("id").id
    pages = {
        reverse("web:board"): ['id="kanban" data-live'],
        reverse("web:list"): ['id="live-list" data-live'],
        reverse("web:ticket", args=[ticket.public_id]): [
            'id="live-route" data-live',
            'id="live-timeline" data-live',
            'id="live-steps" data-live="careful"',
        ],
        reverse("web:notifications"): ['id="live-notes" data-live'],
    }
    for url, marks in pages.items():
        html = boss.get(url).content.decode()
        assert f'data-live-event="{latest}"' in html, url
        assert "web/live.js" in html, url
        for mark in marks:
            assert mark in html, (url, mark)
    tv = signed_in(org.it_tv).get(reverse("board", args=["IT"])).content.decode()
    assert 'data-live-url="/live/"' in tv


def test_a_tv_can_sign_out(org):
    tv = signed_in(org.it_tv)
    page = tv.get(reverse("board", args=["IT"])).content.decode()
    assert f'action="{reverse("logout")}"' in page
    assert tv.post(reverse("logout")).status_code == 302
    assert tv.get(reverse("board", args=["IT"])).status_code == 302  # back to sign-in


def test_a_tv_account_can_sign_out_from_its_board(org):
    tv = signed_in(org.it_tv)
    page = tv.get(reverse("board", args=["IT"])).content.decode()
    assert 'class="tv-sign-out"' in page and f'action="{reverse("logout")}"' in page
    tv.post(reverse("logout"))
    assert tv.get(reverse("board", args=["IT"])).status_code == 302  # back to the sign-in page
