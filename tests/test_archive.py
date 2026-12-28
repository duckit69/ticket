"""Closed tickets leave the lists after 4 days and are deleted after a year."""

import os
from datetime import timedelta

from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.notifications.models import Notification
from apps.tickets import services
from apps.tickets.models import Attachment, Ticket, TicketEvent, TicketStatus
from apps.tickets.services import Target


def make(org, title, closed_days_ago=None, status=TicketStatus.CLOSED):
    ticket = services.create_ticket(
        actor=org.store_boss, requested_by="Lina", title=title, targets=[Target(team=org.it)]
    )
    if closed_days_ago is not None:
        Ticket.objects.filter(pk=ticket.pk).update(
            status=status, closed_at=timezone.now() - timedelta(days=closed_days_ago)
        )
    ticket.refresh_from_db()
    return ticket


def page(user, url, **params) -> str:
    client = Client()
    client.force_login(user)
    return client.get(url, params).content.decode()


def test_closed_tickets_leave_the_lists_after_four_days(org):
    make(org, "Open one")
    make(org, "Closed yesterday", closed_days_ago=1)
    old = make(org, "Closed last week", closed_days_ago=7)
    make(org, "Cancelled last week", closed_days_ago=7, status=TicketStatus.CANCELLED)

    for user, url in (
        (org.store_boss, reverse("web:my-requests")),
        (org.it_boss, reverse("web:list")),
    ):
        shown = page(user, url)
        assert "Open one" in shown and "Closed yesterday" in shown
        assert "Closed last week" not in shown and "Cancelled last week" not in shown

    with_archive = page(org.it_boss, reverse("web:list"), archived="1")
    assert "Closed last week" in with_archive and "Cancelled last week" in with_archive

    # still opens by its number, with a note saying when it goes
    detail = page(org.store_boss, reverse("web:ticket", args=[old.public_id]))
    assert "Archivé" in detail
    found = Client()
    found.force_login(org.store_boss)
    assert found.get(reverse("web:search"), {"q": old.public_id}).url.endswith(old.public_id + "/")

    # other apps keep the full history
    api = APIClient()
    api.force_authenticate(org.it_boss)
    titles = [t["title"] for t in api.get("/api/v1/tickets/").json()["results"]]
    assert "Closed last week" in titles


def test_tickets_are_deleted_a_year_after_closing(org, django_capture_on_commit_callbacks):
    kept_open = make(org, "Still open")
    kept = make(org, "Closed 300 days ago", closed_days_ago=300)
    gone = make(org, "Closed 400 days ago", closed_days_ago=400)
    attachment = Attachment.objects.create(
        ticket=gone,
        file=ContentFile(b"%PDF-1.4 test", name="note.pdf"),
        name="note.pdf",
        size=13,
        content_type="application/pdf",
        uploaded_by=org.store_boss,
    )
    stored = attachment.file.path
    assert TicketEvent.objects.filter(ticket=gone).exists()

    with django_capture_on_commit_callbacks(execute=True):  # files go once the rows are gone
        call_command("close_resolved_tickets", verbosity=0)

    assert not Ticket.objects.filter(pk=gone.pk).exists()
    assert Ticket.objects.filter(pk__in=[kept.pk, kept_open.pk]).count() == 2
    assert not TicketEvent.objects.filter(ticket_id=gone.pk).exists()
    assert not Notification.objects.filter(event__ticket_id=gone.pk).exists()
    assert not os.path.exists(stored)
