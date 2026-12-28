"""Who can create, claim, assign and see what."""

import pytest

from apps.accounts.models import Membership
from apps.tickets import services
from apps.tickets.errors import Conflict, InvalidData, NotAllowed
from apps.tickets.queries import is_handler, my_queue, visible_tickets
from apps.tickets.services import Target


def general(org, creator=None, team=None):
    return services.create_ticket(
        actor=creator or org.store_boss,
        requested_by="Lina Benali",
        title="Till",
        targets=[Target(team=team or org.it)],
    )


def first_step(ticket):
    return ticket.steps.get(position=0)


# --- Creating ---------------------------------------------------------------


def test_only_the_store_manager_creates_for_a_store(org):
    assert general(org, creator=org.store_boss).creator_team == org.store
    assert general(org, creator=org.store_boss).store == org.store
    with pytest.raises(NotAllowed):
        general(org, creator=org.store_clerk)


def test_people_without_team_cannot_create(org):
    with pytest.raises(NotAllowed):
        general(org, creator=org.outsider)
    with pytest.raises(NotAllowed):
        general(org, creator=org.it_tv)  # viewers only watch


def test_super_admin_creates_without_team(org):
    assert general(org, creator=org.admin).creator_team is None


def test_member_of_two_teams_must_choose(org):
    Membership.objects.create(user=org.hr_ana, team=org.it)
    with pytest.raises(InvalidData):
        general(org, creator=org.hr_ana)
    ticket = services.create_ticket(
        actor=org.hr_ana, title="x", targets=[Target(team=org.it)], creator_team=org.hr
    )
    assert ticket.creator_team == org.hr
    with pytest.raises(NotAllowed):
        services.create_ticket(
            actor=org.hr_ana, title="x", targets=[Target(team=org.it)], creator_team=org.store
        )


# --- Claiming and assigning -------------------------------------------------


def test_two_people_cannot_claim_the_same_step(org):
    ticket = general(org)
    step = first_step(ticket)
    services.claim_step(org.it_sami, ticket, step.pk)
    with pytest.raises(Conflict):
        services.claim_step(org.it_boss, ticket, step.pk)
    # claiming your own step again is harmless
    services.claim_step(org.it_sami, ticket, step.pk)


def test_only_team_members_claim(org):
    ticket = general(org)
    for person in (org.hr_ana, org.outsider, org.it_tv):
        with pytest.raises(NotAllowed):
            services.claim_step(person, ticket, first_step(ticket).pk)


def test_confidential_steps_are_assigned_by_the_manager(org, templates):
    ticket = services.create_ticket(actor=org.hr_boss, title="Leaving", template_key="offboarding")
    step = first_step(ticket)
    with pytest.raises(NotAllowed):
        services.claim_step(org.hr_ana, ticket, step.pk)
    ticket = services.assign_step(org.hr_boss, ticket, step.pk, org.hr_ana)
    assert first_step(ticket).claimed_by == org.hr_ana
    assert ticket in visible_tickets(org.hr_ana)


def test_assign_rules(org):
    ticket = general(org)
    step = first_step(ticket)
    with pytest.raises(NotAllowed):
        services.assign_step(org.it_sami, ticket, step.pk, org.it_sami)  # not a manager
    with pytest.raises(InvalidData):
        services.assign_step(org.it_boss, ticket, step.pk, org.hr_ana)  # not in IT
    with pytest.raises(InvalidData):
        services.assign_step(org.it_boss, ticket, step.pk, org.it_tv)  # viewers do not work
    ticket = services.assign_step(org.it_boss, ticket, step.pk, org.it_sami)
    ticket = services.assign_step(org.it_boss, ticket, step.pk, org.it_boss)  # reassign
    assert first_step(ticket).claimed_by == org.it_boss
    assigned = ticket.events.filter(type="step.assigned").last()
    assert assigned.payload["previous"] == "it_sami"


def test_personal_steps_are_reassigned_by_super_admins_only(org):
    ticket = services.create_ticket(actor=org.hr_ana, title="x", targets=[Target(user=org.it_sami)])
    step = first_step(ticket)
    with pytest.raises(NotAllowed):
        services.assign_step(org.it_boss, ticket, step.pk, org.it_boss)
    ticket = services.assign_step(org.admin, ticket, step.pk, org.it_boss)
    assert first_step(ticket).user == org.it_boss


def test_unclaim_by_holder_or_manager(org):
    ticket = general(org)
    step = first_step(ticket)
    with pytest.raises(Conflict):
        services.unclaim_step(org.it_sami, ticket, step.pk)  # nobody has it
    services.claim_step(org.it_sami, ticket, step.pk)
    with pytest.raises(NotAllowed):
        services.unclaim_step(org.hr_ana, ticket, step.pk)
    ticket = services.unclaim_step(org.it_boss, ticket, step.pk)
    assert first_step(ticket).claimed_by is None
    assert ticket.status == "open"


def test_working_on_someone_elses_step_is_refused(org):
    ticket = general(org)
    step = first_step(ticket)
    services.claim_step(org.it_sami, ticket, step.pk)
    with pytest.raises(NotAllowed):
        services.complete_step(org.hr_ana, ticket, step.pk)
    # the IT manager may finish it
    ticket = services.complete_step(org.it_boss, ticket, step.pk)
    assert ticket.status == "resolved"


def test_completing_an_unclaimed_step_claims_it(org):
    ticket = general(org)
    ticket = services.complete_step(org.it_sami, ticket, first_step(ticket).pk)
    assert first_step(ticket).completed_by == org.it_sami
    assert ticket.events.filter(type="step.claimed").exists()


def test_unknown_step_is_refused(org):
    ticket = general(org)
    other = general(org)
    with pytest.raises(InvalidData):
        services.claim_step(org.it_sami, ticket, first_step(other).pk)


# --- Seeing -----------------------------------------------------------------


def test_visibility(org, templates):
    ticket = general(org)
    assert ticket in visible_tickets(org.store_boss)  # creator
    assert ticket in visible_tickets(org.it_sami)  # in his team's queue
    assert ticket in visible_tickets(org.it_boss)
    assert ticket in visible_tickets(org.admin)
    assert ticket not in visible_tickets(org.hr_ana)
    assert ticket not in visible_tickets(org.outsider)
    assert ticket not in visible_tickets(org.it_tv)  # the TV only sees the board

    assert not is_handler(org.store_boss, ticket)  # creator gets the tracking view
    assert is_handler(org.it_sami, ticket)
    assert is_handler(org.admin, ticket)


def test_confidential_tickets_are_hidden_from_members(org, templates):
    ticket = services.create_ticket(actor=org.hr_boss, title="Leaving", template_key="offboarding")
    assert ticket not in visible_tickets(org.hr_ana)
    assert ticket in visible_tickets(org.hr_boss)
    assert not my_queue(org.hr_ana).exists()
    assert my_queue(org.hr_boss).count() == 1


def test_managers_keep_seeing_tickets_that_left_their_team(org):
    ticket = services.create_ticket(
        actor=org.store_boss,
        requested_by="Lina Benali",
        title="x",
        targets=[Target(team=org.it), Target(team=org.hr)],
    )
    services.complete_step(org.it_sami, ticket, first_step(ticket).pk)
    assert ticket in visible_tickets(org.it_boss)
    assert ticket in visible_tickets(org.it_sami)  # he did a step
    assert ticket in visible_tickets(org.hr_ana)  # now in HR's queue


def test_internal_notes_only_from_handlers(org):
    ticket = general(org)
    with pytest.raises(NotAllowed):
        services.add_comment(org.store_boss, ticket, "hidden?", internal=True)
    note = services.add_comment(org.it_sami, ticket, "Needs a new part", internal=True)
    assert note.is_internal
    ticket.refresh_from_db()
    assert ticket.version == 1  # comments do not block edits


# --- Where a store may send -------------------------------------------------


def test_store_sends_only_to_departments(org):
    from apps.accounts.models import Team

    other_store = Team.objects.create(code="024", name="Clarks Oran", kind=Team.Kind.STORE)
    ticket = services.create_ticket(
        actor=org.store_boss,
        requested_by="Lina Benali",
        title="Till",
        targets=[Target(team=org.it), Target(team=org.hr)],
    )
    assert ticket.steps.count() == 2

    with pytest.raises(NotAllowed) as error:
        services.create_ticket(
            actor=org.store_boss,
            requested_by="Lina Benali",
            title="x",
            targets=[Target(team=org.it), Target(team=other_store)],
        )
    assert "Clarks Oran" in error.value.message
    with pytest.raises(NotAllowed):  # not to a person either (supervisors come later)
        services.create_ticket(
            actor=org.store_boss,
            requested_by="Lina Benali",
            title="x",
            targets=[Target(user=org.it_sami)],
        )


def test_departments_still_send_anywhere(org):
    ticket = services.create_ticket(
        actor=org.hr_ana,
        title="Uniforms",
        targets=[Target(team=org.store), Target(user=org.it_sami)],
    )
    assert ticket.steps.count() == 2
    admin_ticket = services.create_ticket(
        actor=org.admin, title="x", targets=[Target(team=org.store)]
    )
    assert admin_ticket.creator_team is None


def test_store_step_forwards_only_to_departments(org):
    from apps.accounts.models import Team

    other_store = Team.objects.create(code="024", name="Clarks Oran", kind=Team.Kind.STORE)
    ticket = services.create_ticket(
        actor=org.hr_ana, title="Uniforms", targets=[Target(team=org.store)]
    )
    step = first_step(ticket)
    with pytest.raises(NotAllowed):
        services.complete_step(
            org.store_boss, ticket, step.pk, forward_to=[Target(team=other_store)]
        )
    step.refresh_from_db()
    assert step.state == "active"  # nothing was saved
    ticket = services.complete_step(
        org.store_boss, ticket, step.pk, forward_to=[Target(team=org.it)]
    )
    assert first_step(ticket).state == "done"
    assert ticket.steps.get(position=1).team == org.it
