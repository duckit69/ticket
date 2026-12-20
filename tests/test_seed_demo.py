"""The demo data command used to try the app on a PC."""

import pytest
from django.core.management import CommandError, call_command

from apps.accounts.models import User
from apps.tickets.models import Attachment, Ticket


def test_demo_fills_every_stage(db, settings):
    settings.DEBUG = True
    call_command("seed_demo", verbosity=0)
    statuses = set(Ticket.objects.values_list("status", flat=True))
    assert statuses == {
        "open",
        "in_progress",
        "waiting_on_requester",
        "resolved",
        "closed",
        "cancelled",
    }
    assert Attachment.objects.exists()
    assert User.objects.get(username="k.ould").check_password("Demo-2026!")


def test_demo_refuses_to_mix_with_existing_tickets_and_resets(db, settings):
    settings.DEBUG = True
    call_command("seed_demo", verbosity=0)
    with pytest.raises(CommandError):
        call_command("seed_demo", verbosity=0)
    admin = User.objects.create_superuser("boss", password="x")
    call_command("seed_demo", reset=True, verbosity=0)
    assert Ticket.objects.count() == 23
    assert Ticket.objects.filter(public_id__endswith="-000001").exists()  # numbering restarted
    assert User.objects.filter(pk=admin.pk).exists()  # super admins are kept


def test_demo_never_runs_in_production(db, settings):
    settings.DEBUG = False
    with pytest.raises(CommandError):
        call_command("seed_demo")
    assert not Ticket.objects.exists()
