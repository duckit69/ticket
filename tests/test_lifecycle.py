"""The life of a ticket, tested through services.py (no HTTP)."""

import re
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.tickets import services
from apps.tickets.errors import Conflict, InvalidData, NotAllowed, StaleVersion
from apps.tickets.models import TicketEvent, TicketStatus, TicketStep
from apps.tickets.services import Target
from apps.workflows.models import WorkflowTemplate

State = TicketStep.State
Event = TicketEvent.Type


def onboarding(org):
    return services.create_ticket(
        actor=org.hr_ana, title="New worker: Yacine", template_key="onboarding", store=org.store
    )


def step_at(ticket, position):
    return ticket.steps.get(position=position)


def events_of(ticket):
    return list(ticket.events.values_list("type", flat=True))


def test_public_id_looks_like_tck_year_number(org, templates):
    first, second = onboarding(org), onboarding(org)
    year = timezone.localdate().year
    assert re.fullmatch(rf"TCK-{year}-\d{{6}}", first.public_id)
    assert int(second.public_id[-6:]) == int(first.public_id[-6:]) + 1


def test_onboarding_goes_hr_it_hr_store_then_creator_confirms(org, templates):
    ticket = onboarding(org)
    assert ticket.is_confidential
    assert ticket.status == TicketStatus.OPEN
    assert ticket.current_position == 0
    assert step_at(ticket, 3).team == org.store  # "goes to ticket store"

    # HR: the manager takes it (confidential: members cannot claim) and fills the form
    hr_step = step_at(ticket, 0)
    ticket = services.claim_step(org.hr_boss, ticket, hr_step.pk)
    assert ticket.status == TicketStatus.IN_PROGRESS
    ticket = services.complete_step(
        org.hr_boss,
        ticket,
        hr_step.pk,
        data={"full_name": "Yacine B.", "job_title": "Vendeur", "start_date": "2027-01-04"},
    )
    assert ticket.current_position == 1
    assert ticket.status == TicketStatus.OPEN

    # IT
    it_step = step_at(ticket, 1)
    ticket = services.complete_step(
        org.it_boss, ticket, it_step.pk, data={"work_email": "yacine@tradifoot.dz"}
    )
    # HR again, then the store
    ticket = services.complete_step(org.hr_boss, ticket, step_at(ticket, 2).pk)
    ticket = services.complete_step(org.store_boss, ticket, step_at(ticket, 3).pk)

    assert ticket.status == TicketStatus.RESOLVED
    assert ticket.current_position is None
    ticket = services.confirm_resolution(org.hr_ana, ticket)
    assert ticket.status == TicketStatus.CLOSED
    assert ticket.closed_at is not None
    assert events_of(ticket)[0] == Event.CREATED
    assert events_of(ticket)[-2:] == [Event.RESOLVED, Event.CLOSED]


def test_every_change_increments_the_version(org, templates):
    ticket = onboarding(org)
    v = ticket.version
    ticket = services.claim_step(org.hr_boss, ticket, step_at(ticket, 0).pk)
    assert ticket.version == v + 1


def test_stale_if_match_version_is_refused(org, templates):
    ticket = onboarding(org)
    with pytest.raises(StaleVersion):
        services.claim_step(org.hr_boss, ticket, step_at(ticket, 0).pk, expected_version=99)


def test_required_form_fields_are_checked(org, templates):
    ticket = onboarding(org)
    with pytest.raises(InvalidData) as error:
        services.complete_step(org.hr_boss, ticket, step_at(ticket, 0).pk, data={})
    assert set(error.value.details) == {"full_name", "job_title", "start_date"}


def test_events_never_contain_form_values(org, templates):
    ticket = onboarding(org)
    services.complete_step(
        org.hr_boss,
        ticket,
        step_at(ticket, 0).pk,
        data={"full_name": "Yacine B.", "job_title": "Vendeur", "start_date": "2027-01-04"},
    )
    completed = ticket.events.get(type=Event.STEP_COMPLETED)
    assert completed.payload == {"filled_fields": ["full_name", "job_title", "start_date"]}
    assert "Yacine" not in str(list(ticket.events.values_list("payload", flat=True)))


def test_send_back_returns_to_the_person_who_did_the_previous_step(org, templates):
    ticket = onboarding(org)
    ticket = services.complete_step(
        org.hr_boss,
        ticket,
        step_at(ticket, 0).pk,
        data={"full_name": "Y", "job_title": "V", "start_date": "2027-01-04"},
    )
    ticket = services.send_back(org.it_boss, ticket, step_at(ticket, 1).pk, "Name is wrong")

    hr_step = step_at(ticket, 0)
    assert ticket.current_position == 0
    assert hr_step.state == State.ACTIVE
    assert hr_step.claimed_by == org.hr_boss
    assert step_at(ticket, 1).state == State.PENDING
    assert ticket.comments.get().body == "Name is wrong"

    # HR fixes it and IT gets it again
    ticket = services.complete_step(
        org.hr_boss,
        ticket,
        hr_step.pk,
        data={"full_name": "Yacine", "job_title": "V", "start_date": "2027-01-04"},
    )
    assert ticket.current_position == 1


def test_send_back_from_first_step_waits_for_the_creator(org):
    ticket = services.create_ticket(
        actor=org.store_boss,
        requested_by="Lina Benali",
        title="Printer broken",
        targets=[Target(team=org.it)],
    )
    ticket = services.send_back(org.it_sami, ticket, step_at(ticket, 0).pk, "Which printer?")
    assert ticket.status == TicketStatus.WAITING_ON_REQUESTER
    assert ticket.current_position is None

    with pytest.raises(NotAllowed):
        services.resubmit(org.it_sami, ticket)
    ticket = services.resubmit(org.store_boss, ticket, comment="The one at the cash desk")
    assert ticket.status == TicketStatus.OPEN
    assert step_at(ticket, 0).state == State.ACTIVE


def test_general_ticket_sequential_and_parallel(org):
    seq = services.create_ticket(
        actor=org.hr_ana, title="Badge", targets=[Target(team=org.it), Target(team=org.hr)]
    )
    assert [s.position for s in seq.steps.all()] == [0, 1]
    assert seq.active_steps.count() == 1

    par = services.create_ticket(
        actor=org.hr_ana,
        title="Move",
        targets=[Target(team=org.it), Target(team=org.store)],
        parallel=True,
    )
    assert par.active_steps.count() == 2
    it_step, store_step = par.steps.order_by("id")
    par = services.complete_step(org.it_sami, par, it_step.pk)
    assert par.status != TicketStatus.RESOLVED  # the store has not finished yet
    par = services.complete_step(org.store_boss, par, store_step.pk)
    assert par.status == TicketStatus.RESOLVED


def test_ticket_sent_to_a_person_is_theirs_at_once(org):
    ticket = services.create_ticket(
        actor=org.hr_ana, title="Question", targets=[Target(user=org.it_sami)]
    )
    step = step_at(ticket, 0)
    assert step.claimed_by == org.it_sami
    assert ticket.status == TicketStatus.IN_PROGRESS
    with pytest.raises(Conflict):
        services.unclaim_step(org.it_sami, ticket, step.pk)


def test_forward_adds_the_next_step(org):
    ticket = services.create_ticket(
        actor=org.store_boss,
        requested_by="Lina Benali",
        title="Contract question",
        targets=[Target(team=org.it)],
    )
    ticket = services.complete_step(
        org.it_sami,
        ticket,
        step_at(ticket, 0).pk,
        forward_to=[Target(team=org.hr)],
        comment="This is for HR",
    )
    assert ticket.current_position == 1
    assert step_at(ticket, 1).team == org.hr
    assert Event.STEP_ADDED in events_of(ticket)


def test_skip_only_for_skippable_steps_and_managers(org, templates):
    template = WorkflowTemplate.objects.get(key="equipment-request")
    draft = template.current_version().copy_as_draft()
    draft.steps.filter(position=0).update(skippable=True)
    draft.publish()

    ticket = services.create_ticket(
        actor=org.store_boss,
        requested_by="Lina Benali",
        title="New scanner",
        template_key="equipment-request",
    )
    step = step_at(ticket, 0)
    with pytest.raises(NotAllowed):
        services.skip_step(org.it_sami, ticket, step.pk, "urgent")
    with pytest.raises(InvalidData):
        services.skip_step(org.it_boss, ticket, step.pk, "  ")
    ticket = services.skip_step(org.it_boss, ticket, step.pk, "Already approved by phone")
    assert step_at(ticket, 0).state == State.SKIPPED
    assert ticket.current_position == 1

    with pytest.raises(Conflict):  # step 1 is not skippable
        services.skip_step(org.it_boss, ticket, step_at(ticket, 1).pk, "no")


def test_reopen_gives_the_ticket_back_to_the_last_step(org):
    ticket = services.create_ticket(
        actor=org.store_boss,
        requested_by="Lina Benali",
        title="Screen",
        targets=[Target(team=org.it)],
    )
    ticket = services.complete_step(org.it_sami, ticket, step_at(ticket, 0).pk)
    assert ticket.status == TicketStatus.RESOLVED

    with pytest.raises(InvalidData):
        services.reopen(org.store_boss, ticket, "")
    ticket = services.reopen(org.store_boss, ticket, "Still black")
    assert ticket.status == TicketStatus.IN_PROGRESS
    assert step_at(ticket, 0).claimed_by == org.it_sami
    assert ticket.resolved_at is None


def test_cancel_by_creator_only(org):
    ticket = services.create_ticket(
        actor=org.store_boss,
        requested_by="Lina Benali",
        title="Light",
        targets=[Target(team=org.it)],
    )
    with pytest.raises(NotAllowed):
        services.cancel(org.it_sami, ticket)
    ticket = services.cancel(org.store_boss, ticket, "Fixed it myself")
    assert ticket.status == TicketStatus.CANCELLED
    with pytest.raises(Conflict):
        services.cancel(org.store_boss, ticket)
    with pytest.raises(Conflict):
        services.claim_step(org.it_sami, ticket, step_at(ticket, 0).pk)


def test_update_title_by_creator(org):
    ticket = services.create_ticket(
        actor=org.store_boss,
        requested_by="Lina Benali",
        title="Ligt",
        targets=[Target(team=org.it)],
    )
    ticket = services.update_ticket(org.store_boss, ticket, {"title": "Light"})
    assert ticket.title == "Light"
    assert ticket.events.filter(type=Event.UPDATED).exists()
    with pytest.raises(NotAllowed):
        services.update_ticket(org.it_sami, ticket, {"title": "x"})
    with pytest.raises(InvalidData):
        services.update_ticket(org.store_boss, ticket, {"title": " "})


def test_auto_close_after_days(org):
    ticket = services.create_ticket(
        actor=org.store_boss, requested_by="Lina Benali", title="A", targets=[Target(team=org.it)]
    )
    ticket = services.complete_step(org.it_sami, ticket, step_at(ticket, 0).pk)
    assert services.auto_close_resolved(timezone.now() - timedelta(days=7)) == 0
    assert services.auto_close_resolved(timezone.now() + timedelta(seconds=1)) == 1
    ticket.refresh_from_db()
    assert ticket.status == TicketStatus.CLOSED
    closed = ticket.events.get(type=Event.CLOSED)
    assert closed.actor is None and closed.payload == {"automatic": True}


def test_template_edit_does_not_change_running_tickets(org, templates):
    old = onboarding(org)
    template = WorkflowTemplate.objects.get(key="onboarding")
    draft = template.current_version().copy_as_draft()
    draft.steps.filter(position=3).delete()  # new rule: no store step
    draft.publish()

    new = onboarding(org)
    assert old.steps.count() == 4
    assert new.steps.count() == 3
    assert new.template_version.number == 2


def test_create_validation(org, templates):
    with pytest.raises(InvalidData):
        services.create_ticket(actor=org.hr_ana, title=" ", targets=[Target(team=org.it)])
    with pytest.raises(InvalidData):
        services.create_ticket(actor=org.hr_ana, title="x", targets=[])
    with pytest.raises(InvalidData):
        services.create_ticket(actor=org.hr_ana, title="x", template_key="onboarding")  # no store
    with pytest.raises(InvalidData):
        services.create_ticket(actor=org.hr_ana, title="x", template_key="nope")
    with pytest.raises(InvalidData):
        services.create_ticket(actor=org.hr_ana, title="x", targets=[Target(team=org.it)] * 11)
    with pytest.raises(InvalidData):
        services.create_ticket(
            actor=org.hr_ana, title="x", targets=[Target(team=org.it)], store=org.hr
        )
