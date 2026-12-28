"""
Everything that changes a ticket goes through this file.

Each operation:
  1. locks the ticket row (two people can never change it at the same time),
  2. checks the If-Match version if the client sent one,
  3. checks the rules (policies.py) and the ticket's state,
  4. makes the change, recomputes the status, adds 1 to `version`,
  5. writes one event per thing that happened (and the notifications).
All of it in one database transaction: either everything is saved or nothing.

Views only call these functions; they hold no business rules.
"""

from contextlib import contextmanager
from dataclasses import dataclass

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, Max, Min
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.accounts.models import Membership, Team, User
from apps.notifications.services import notify_for_event
from apps.workflows.fields import clean_step_data
from apps.workflows.models import WorkflowTemplate

from . import policies
from .attachments import check_uploads
from .errors import Conflict, InvalidData, NotAllowed, StaleVersion
from .models import (
    Attachment,
    Comment,
    Priority,
    Ticket,
    TicketCounter,
    TicketEvent,
    TicketStatus,
    TicketStep,
)
from .queries import is_handler

Event = TicketEvent.Type
State = TicketStep.State
MAX_TARGETS = 10


@dataclass(frozen=True)
class Target:
    """Where a general ticket goes: a team or one person."""

    team: Team | None = None
    user: User | None = None

    @property
    def label(self) -> str:
        return self.team.name if self.team else str(self.user)


# --- Creating ---------------------------------------------------------------


def create_ticket(
    *,
    actor: User,
    title: str,
    description: str = "",
    template_key: str | None = None,
    targets: list[Target] | None = None,
    parallel: bool = False,
    creator_team: Team | None = None,
    store: Team | None = None,
    files=(),
    request_data: dict | None = None,
    requested_by: str = "",
    priority: str = Priority.NORMAL,
) -> Ticket:
    """
    Two kinds of tickets:
      - from a template (template_key): steps come from the template's current version,
        and the sender fills the template's request form (`request_data`);
      - general: the creator lists `targets`, one after another or all at once (parallel).
    A template ticket without a title is named after the template.
    A store shares one account, so a ticket sent from a store names the person
    who asks (`requested_by`).
    """
    if not title.strip() and not template_key:
        raise InvalidData(_("A title is required."), {"title": "Required."})
    creator_team = _resolve_creator_team(actor, creator_team)
    requested_by = " ".join(requested_by.split())[:100]
    if creator_team and creator_team.is_store and not requested_by:
        raise InvalidData(
            _("Please write who is asking (first and last name)."), {"requested_by": "Required."}
        )
    if store is None and creator_team is not None and creator_team.is_store:
        store = creator_team
    if store is not None and not store.is_store:
        raise InvalidData(_("This team is not a store."), {"store": "Must be a store."})
    checked_files = check_uploads(files)
    priority = _check_priority(priority)

    with transaction.atomic():
        ticket = Ticket(
            priority=priority,
            public_id=_next_public_id(),
            title=title.strip(),
            description=description,
            creator=actor,
            creator_team=creator_team,
            store=store,
            requested_by_name=requested_by,
        )
        if template_key:
            planned_steps = _steps_from_template(ticket, template_key, store)
            ticket.request_data = _check_request(ticket, request_data)
            if not ticket.title:
                ticket.title = _default_title(ticket)
        elif request_data:
            raise InvalidData(
                _("Only a process has a request form."), {"request_data": "Not expected."}
            )
        else:
            planned_steps = _steps_from_targets(ticket, targets or [], parallel)
        ticket.save()
        for step in planned_steps:
            step.ticket = ticket
            step.save()

        _store_files(ticket, actor, checked_files, comment=None, internal=False)
        change = _Change(ticket, actor)
        change.emit(
            Event.CREATED,
            template=template_key or None,
            parallel=parallel,
            files=len(checked_files),
        )
        _activate_next_position(change)
        _refresh_status(ticket)
        ticket.save()
        change.write_events()
    return ticket


def _resolve_creator_team(actor: User, team: Team | None) -> Team | None:
    if team is not None:
        if not policies.can_create_from(actor, team):
            raise NotAllowed(_("You cannot create tickets for this team."))
        return team

    candidates = [
        membership.team
        for membership in Membership.objects.filter(user=actor).select_related("team")
        if policies.can_create_from(actor, membership.team)
    ]
    if len(candidates) == 1:
        return candidates[0]
    if actor.is_superuser:
        return None
    if not candidates:
        raise NotAllowed(_("You are not allowed to create tickets."))
    raise InvalidData(
        _("You belong to several teams: choose the one you are sending from."),
        {"creator_team": "Required."},
    )


def _steps_from_template(ticket: Ticket, key: str, store: Team | None) -> list[TicketStep]:
    template = WorkflowTemplate.objects.filter(key=key, is_active=True).first()
    version = template.current_version() if template else None
    if version is None:
        raise InvalidData(
            _("No published template %(key)r.") % {"key": key}, {"template": "Unknown."}
        )

    if not template.can_be_started_from(ticket.creator_team):
        raise NotAllowed(
            _("%(name)s cannot be sent from %(team)s.")
            % {"name": template.name, "team": ticket.creator_team.name}
        )
    ticket.template_version = version
    ticket.is_confidential = template.is_confidential
    steps = []
    for definition in version.steps.select_related("team"):
        if definition.goes_to_ticket_store and store is None:
            raise InvalidData(_("This template needs a store."), {"store": "Required."})
        steps.append(
            TicketStep(
                position=definition.position,
                name=definition.name,
                team=store if definition.goes_to_ticket_store else definition.team,
                fields=definition.fields,
                skippable=definition.skippable,
            )
        )
    return steps


def _default_title(ticket: Ticket) -> str:
    """
    The template's name, followed by the first column of its first "rows" field,
    e.g. "Création de compte Cegid – Bilel Bouzidi, Aymen Djouada".
    """
    title = ticket.template_version.template.name
    for field in ticket.template_version.request_fields:
        if field.get("type") == "rows":
            first = field["columns"][0]["name"]
            names = [str(row.get(first, "")) for row in ticket.request_data.get(field["name"], [])]
            if any(names):
                title = f"{title} – {', '.join(n for n in names if n)}"
            break
    return title if len(title) <= 200 else title[:199] + "…"


def _check_request(ticket: Ticket, data: dict | None) -> dict:
    """The sender's answers to the template's request form, checked like a step's form."""
    try:
        return clean_step_data(ticket.template_version.request_fields, data or {})
    except ValidationError as error:
        raise InvalidData(_("Some fields are missing or wrong."), error.message_dict) from None


def _steps_from_targets(ticket: Ticket, targets: list[Target], parallel: bool) -> list[TicketStep]:
    if not targets:
        raise InvalidData(_("Choose at least one destination."), {"targets": "Required."})
    if len(targets) > MAX_TARGETS:
        raise InvalidData(
            _("At most %(n)d destinations.") % {"n": MAX_TARGETS}, {"targets": "Too many."}
        )
    _check_destinations(ticket.creator_team, targets, "targets")
    return [
        TicketStep(
            position=0 if parallel else index,
            name=target.label,
            team=target.team,
            user=target.user,
        )
        for index, target in enumerate(targets)
    ]


def _next_public_id() -> str:
    """TCK-2026-000123. The counter row is locked, so numbers never repeat."""
    year = timezone.localdate().year
    TicketCounter.objects.get_or_create(year=year)
    counter = TicketCounter.objects.select_for_update().get(year=year)
    counter.last_number += 1
    counter.save(update_fields=["last_number"])
    return f"{settings.TICKET_ID_PREFIX}-{year}-{counter.last_number:06d}"


# --- Working on a step ------------------------------------------------------


def claim_step(actor: User, ticket: Ticket, step_id: int, expected_version=None) -> Ticket:
    with _change(ticket, actor, expected_version) as change:
        step = _active_step(change.ticket, step_id)
        if step.claimed_by_id == actor.pk:
            return change.ticket  # already yours: nothing to do
        if step.claimed_by_id is not None:
            raise Conflict(_("Someone else already took this step."))
        if not policies.can_claim(actor, step):
            raise NotAllowed(_("You cannot take this step."))
        _set_claim(step, actor)
        change.emit(Event.STEP_CLAIMED, step=step)
    return change.ticket


def unclaim_step(actor: User, ticket: Ticket, step_id: int, expected_version=None) -> Ticket:
    with _change(ticket, actor, expected_version) as change:
        step = _active_step(change.ticket, step_id)
        if step.claimed_by_id is None:
            raise Conflict(_("Nobody has this step."))
        if step.user_id:
            raise Conflict(_("This step was sent to one person; a manager can reassign it."))
        if step.claimed_by_id != actor.pk and not policies.can_manage_step(actor, step):
            raise NotAllowed(_("Only the person on it or a manager can release this step."))
        released = step.claimed_by.username
        _set_claim(step, None)
        change.emit(Event.STEP_UNCLAIMED, step=step, released=released)
    return change.ticket


def assign_step(
    actor: User, ticket: Ticket, step_id: int, assignee: User, expected_version=None
) -> Ticket:
    with _change(ticket, actor, expected_version) as change:
        step = _active_step(change.ticket, step_id)
        if not policies.can_manage_step(actor, step):
            raise NotAllowed(_("Only a manager of this team can assign."))
        if step.user_id and not actor.is_superuser:
            raise NotAllowed(_("Only a super admin can reassign a step sent to one person."))
        if not policies.can_be_assigned(assignee, step):
            raise InvalidData(_("This person is not in the team."), {"assignee": "Not in team."})

        previous = step.claimed_by.username if step.claimed_by else None
        if step.user_id:
            step.user = assignee
        _set_claim(step, assignee)
        change.emit(
            Event.STEP_ASSIGNED,
            step=step,
            assignee=assignee.username,
            assignee_id=assignee.pk,
            previous=previous,
        )
    return change.ticket


def complete_step(
    actor: User,
    ticket: Ticket,
    step_id: int,
    data: dict | None = None,
    comment: str = "",
    forward_to: list[Target] | None = None,
    expected_version=None,
) -> Ticket:
    """
    Finish a step. Optionally fill its form (`data`), leave a comment, and
    `forward_to` other teams/people: they are added as the next step.
    When every step of the current position is finished, the next one starts;
    after the last one the ticket is resolved and the creator is asked to confirm.
    """
    with _change(ticket, actor, expected_version) as change:
        step = _active_step(change.ticket, step_id)
        _check_can_work(actor, step, change)
        try:
            step.data = clean_step_data(step.fields, data or {})
        except ValidationError as error:
            raise InvalidData(_("Some fields are missing or wrong."), error.message_dict) from None

        step.state = State.DONE
        step.completed_by = actor
        step.completed_at = timezone.now()
        step.save()
        change.emit(Event.STEP_COMPLETED, step=step, filled_fields=sorted(step.data))

        if comment.strip():
            _add_comment(change, comment, internal=False)
        if forward_to:
            _check_destinations(step.team, forward_to, "forward_to")
            _insert_steps_after(change, step.position, forward_to)
        _finish_position_if_done(change, step.position)
    return change.ticket


def skip_step(
    actor: User, ticket: Ticket, step_id: int, reason: str, expected_version=None
) -> Ticket:
    """Only for steps marked skippable in the template, by the team manager or a super admin."""
    with _change(ticket, actor, expected_version) as change:
        step = _active_step(change.ticket, step_id)
        if not step.skippable:
            raise Conflict(_("This step cannot be skipped."))
        if not policies.can_manage_step(actor, step):
            raise NotAllowed(_("Only a manager of this team can skip a step."))
        _require_text(reason, "reason")

        step.state = State.SKIPPED
        step.completed_by = actor
        step.completed_at = timezone.now()
        step.save()
        comment = _add_comment(change, reason, internal=False)
        change.emit(Event.STEP_SKIPPED, step=step, comment_id=comment.pk)
        _finish_position_if_done(change, step.position)
    return change.ticket


def send_back(
    actor: User, ticket: Ticket, step_id: int, reason: str, expected_version=None
) -> Ticket:
    """
    Reject: the ticket goes back to the previous step, to the person who did it.
    From the first step it goes back to the creator (status waiting_on_requester).
    """
    with _change(ticket, actor, expected_version) as change:
        step = _active_step(change.ticket, step_id)
        _check_can_work(actor, step, change)
        _require_text(reason, "reason")
        comment = _add_comment(change, reason, internal=False)

        for current in change.ticket.steps.filter(position=step.position):
            current.state = State.PENDING
            _set_claim(current, None)

        previous = _last_done_position(change.ticket, before=step.position)
        change.emit(Event.SENT_BACK, step=step, to_position=previous, comment_id=comment.pk)
        if previous is None:
            change.ticket.status = TicketStatus.WAITING_ON_REQUESTER
            change.ticket.current_position = None
        else:
            _reopen_position(change, previous)
    return change.ticket


# --- Creator actions --------------------------------------------------------


def resubmit(actor: User, ticket: Ticket, comment: str = "", expected_version=None) -> Ticket:
    """The creator answers after the ticket was sent back to them."""
    with _change(ticket, actor, expected_version) as change:
        _check_creator(actor, change.ticket)
        if change.ticket.status != TicketStatus.WAITING_ON_REQUESTER:
            raise Conflict(_("The ticket is not waiting for you."))
        if comment.strip():
            _add_comment(change, comment, internal=False)
        change.ticket.status = TicketStatus.OPEN
        change.emit(Event.RESUBMITTED)
        _activate_next_position(change)
    return change.ticket


def confirm_resolution(actor: User, ticket: Ticket, expected_version=None) -> Ticket:
    with _change(ticket, actor, expected_version) as change:
        _check_creator(actor, change.ticket)
        _require_status(change.ticket, TicketStatus.RESOLVED)
        _close(change)
    return change.ticket


def reopen(actor: User, ticket: Ticket, reason: str, expected_version=None) -> Ticket:
    """The creator is not satisfied: the last step gets the ticket back."""
    with _change(ticket, actor, expected_version) as change:
        _check_creator(actor, change.ticket)
        _require_status(change.ticket, TicketStatus.RESOLVED)
        _require_text(reason, "reason")
        last = _last_done_position(change.ticket)
        if last is None:
            raise Conflict(_("No completed step to send the ticket back to."))
        comment = _add_comment(change, reason, internal=False)
        change.ticket.status = TicketStatus.OPEN
        change.ticket.resolved_at = None
        _reopen_position(change, last)
        change.emit(Event.REOPENED, comment_id=comment.pk)
    return change.ticket


def cancel(actor: User, ticket: Ticket, reason: str = "", expected_version=None) -> Ticket:
    with _change(ticket, actor, expected_version) as change:
        _check_creator(actor, change.ticket)
        if change.ticket.is_finished:
            raise Conflict(_("The ticket is already finished."))
        if reason.strip():
            _add_comment(change, reason, internal=False)
        change.ticket.status = TicketStatus.CANCELLED
        change.ticket.current_position = None
        change.ticket.closed_at = timezone.now()
        change.emit(Event.CANCELLED)
    return change.ticket


def update_ticket(actor: User, ticket: Ticket, changes: dict, expected_version=None) -> Ticket:
    """The creator may fix the title or description while the ticket is not finished."""
    allowed = {"title", "description"}
    with _change(ticket, actor, expected_version) as change:
        _check_creator(actor, change.ticket)
        if change.ticket.is_finished:
            raise Conflict(_("A finished ticket cannot be edited."))
        changed = []
        for name, value in changes.items():
            if name in allowed and getattr(change.ticket, name) != value:
                setattr(change.ticket, name, value)
                changed.append(name)
        if "title" in changed:
            _require_text(change.ticket.title, "title")
        if changed:
            change.emit(Event.UPDATED, changed=changed)
    return change.ticket


# --- Comments ---------------------------------------------------------------


def set_priority(actor: User, ticket: Ticket, priority: str, expected_version=None) -> Ticket:
    """The creator, or a team working on the ticket, may mark it urgent (or low)."""
    priority = _check_priority(priority)
    with _change(ticket, actor, expected_version) as change:
        if not policies.can_set_priority(actor, change.ticket):
            raise NotAllowed(_("You cannot change the priority of this ticket."))
        if change.ticket.is_finished:
            raise Conflict(_("A finished ticket cannot be edited."))
        if change.ticket.priority != priority:
            before = change.ticket.priority
            change.ticket.priority = priority
            change.emit(Event.PRIORITY_CHANGED, before=before, after=priority)
    return change.ticket


def _check_priority(value) -> str:
    value = value or Priority.NORMAL
    if value not in Priority.values:
        raise InvalidData(_("Unknown priority."), {"priority": f"One of {Priority.values}."})
    return value


def add_comment(
    actor: User, ticket: Ticket, body: str, internal: bool = False, files=()
) -> Comment:
    """
    A comment, with or without files (a comment can be only files).
    Comments do not change the ticket's version, so they never block someone's edit.
    """
    checked_files = check_uploads(files)
    if not checked_files:
        _require_text(body, "body")
    if internal and not is_handler(actor, ticket):
        raise NotAllowed(_("Only people working on the ticket can write internal notes."))
    with _change(ticket, actor, bump_version=False) as change:
        comment = _add_comment(change, body, internal, files=checked_files)
    return comment


# --- System jobs ------------------------------------------------------------


def auto_close_resolved(older_than) -> int:
    """Close tickets resolved before `older_than` that the creator never confirmed."""
    closed = 0
    for ticket in Ticket.objects.filter(status=TicketStatus.RESOLVED, resolved_at__lt=older_than):
        with _change(ticket, actor=None) as change:
            if change.ticket.status == TicketStatus.RESOLVED:
                _close(change, automatic=True)
                closed += 1
    return closed


# --- Internal helpers -------------------------------------------------------


class _Change:
    """Collects the events of one operation and writes them at the end."""

    def __init__(self, ticket: Ticket, actor: User | None):
        self.ticket = ticket
        self.actor = actor
        self._events = []

    def emit(self, event_type, step=None, internal=False, **payload):
        self._events.append((event_type, step, internal, payload))

    def write_events(self):
        for event_type, step, internal, payload in self._events:
            event = TicketEvent.objects.create(
                ticket=self.ticket,
                type=event_type,
                actor=self.actor,
                step=step,
                status_after=self.ticket.status,
                is_internal=internal,
                payload=payload,
            )
            notify_for_event(event)


@contextmanager
def _change(ticket: Ticket, actor, expected_version=None, bump_version=True):
    with transaction.atomic():
        locked = Ticket.objects.select_for_update().get(pk=ticket.pk)
        if expected_version is not None and locked.version != int(expected_version):
            raise StaleVersion(locked.version)
        change = _Change(locked, actor)
        yield change
        if bump_version:
            _refresh_status(locked)
            locked.version += 1
            locked.save()
        change.write_events()


def _refresh_status(ticket: Ticket):
    """Open or in progress, depending on whether someone is on an active step."""
    if ticket.status not in {TicketStatus.OPEN, TicketStatus.IN_PROGRESS}:
        return
    someone_on_it = ticket.steps.filter(state=State.ACTIVE, claimed_by__isnull=False).exists()
    ticket.status = TicketStatus.IN_PROGRESS if someone_on_it else TicketStatus.OPEN


def _active_step(ticket: Ticket, step_id) -> TicketStep:
    step = ticket.steps.select_related("team", "claimed_by").filter(pk=step_id).first()
    if step is None:
        raise InvalidData(_("This step does not belong to the ticket."), {"step": "Unknown."})
    if ticket.is_finished or step.state != State.ACTIVE:
        raise Conflict(_("This step is not active."))
    step.ticket = ticket  # policies read ticket.is_confidential
    return step


def _check_can_work(actor: User, step: TicketStep, change: _Change):
    if not policies.can_work_on(actor, step):
        raise NotAllowed(_("You cannot work on this step."))
    if step.claimed_by_id is None:
        _set_claim(step, actor)
        change.emit(Event.STEP_CLAIMED, step=step)


def _check_creator(actor: User, ticket: Ticket):
    if not policies.can_act_as_creator(actor, ticket):
        raise NotAllowed(_("Only the ticket creator can do this."))


def _require_status(ticket: Ticket, status):
    if ticket.status != status:
        raise Conflict(_("The ticket must be %(status)s for this.") % {"status": status})


def _require_text(value: str, field: str):
    if not (value or "").strip():
        raise InvalidData(_("%(field)s is required.") % {"field": field}, {field: "Required."})


def _set_claim(step: TicketStep, user: User | None):
    step.claimed_by = user
    step.claimed_at = timezone.now() if user else None
    step.save()


def _activate_next_position(change: _Change):
    """Start the lowest pending position. If there is none, the ticket is resolved."""
    ticket = change.ticket
    position = ticket.steps.filter(state=State.PENDING).aggregate(p=Min("position"))["p"]
    if position is None:
        ticket.status = TicketStatus.RESOLVED
        ticket.current_position = None
        ticket.resolved_at = timezone.now()
        change.emit(Event.RESOLVED)
        return

    ticket.current_position = position
    for step in ticket.steps.filter(position=position, state=State.PENDING):
        step.state = State.ACTIVE
        step.activated_at = timezone.now()
        step.save()
        if step.user_id:  # sent to one person: it is theirs straight away
            _set_claim(step, step.user)
        change.emit(Event.STEP_ACTIVATED, step=step, queue=step.queue_label)


def _finish_position_if_done(change: _Change, position: int):
    still_open = change.ticket.steps.filter(position=position).exclude(
        state__in=[State.DONE, State.SKIPPED]
    )
    if not still_open.exists():
        _activate_next_position(change)


def _last_done_position(ticket: Ticket, before: int | None = None) -> int | None:
    steps = ticket.steps.filter(state=State.DONE)
    if before is not None:
        steps = steps.filter(position__lt=before)
    return steps.aggregate(p=Max("position"))["p"]


def _reopen_position(change: _Change, position: int):
    """Give the steps of `position` back to the people who completed them."""
    change.ticket.current_position = position
    for step in change.ticket.steps.filter(position=position, state=State.DONE):
        step.state = State.ACTIVE
        step.activated_at = timezone.now()
        step.completed_at = None
        _set_claim(step, step.completed_by)  # also saves
        change.emit(Event.STEP_ACTIVATED, step=step, queue=step.queue_label)


def _check_destinations(from_team: Team | None, targets: list[Target], field: str):
    refused = [t.label for t in targets if not policies.can_send_to(from_team, t)]
    if refused:
        raise NotAllowed(
            _("A store can only send tickets to departments (refused: %(names)s).")
            % {"names": ", ".join(refused)},
            {field: "Departments only."},
        )


def _insert_steps_after(change: _Change, position: int, targets: list[Target]):
    if len(targets) > MAX_TARGETS:
        raise InvalidData(
            _("At most %(n)d destinations.") % {"n": MAX_TARGETS}, {"forward_to": "Too many."}
        )
    ticket = change.ticket
    ticket.steps.filter(position__gt=position).update(position=F("position") + 1)
    for target in targets:
        step = TicketStep.objects.create(
            ticket=ticket,
            position=position + 1,
            name=target.label,
            team=target.team,
            user=target.user,
        )
        change.emit(Event.STEP_ADDED, step=step, queue=step.queue_label)


def _add_comment(change: _Change, body: str, internal: bool, files=()) -> Comment:
    comment = Comment.objects.create(
        ticket=change.ticket, author=change.actor, body=(body or "").strip(), is_internal=internal
    )
    _store_files(change.ticket, change.actor, files, comment=comment, internal=internal)
    change.emit(Event.COMMENTED, internal=internal, comment_id=comment.pk, files=len(files))
    return comment


def _store_files(ticket, actor, checked_files, comment, internal: bool):
    """Save files already checked by attachments.check_uploads."""
    for upload, name, content_type, inline in checked_files:
        Attachment.objects.create(
            ticket=ticket,
            comment=comment,
            file=upload,
            name=name,
            content_type=content_type,
            size=upload.size,
            inline=inline,
            is_internal=internal,
            uploaded_by=actor,
        )


def _close(change: _Change, automatic: bool = False):
    change.ticket.status = TicketStatus.CLOSED
    change.ticket.closed_at = timezone.now()
    change.emit(Event.CLOSED, automatic=automatic)


def delete_old_tickets(closed_before) -> int:
    """
    Delete tickets closed or cancelled before `closed_before` (one year by default), with
    their steps, comments, history, notifications and files. Open tickets are never deleted.
    """
    old = Ticket.objects.filter(closed_at__lt=closed_before)
    count = 0
    for ticket in old.iterator(chunk_size=200):
        with transaction.atomic():
            files = [a.file for a in ticket.attachments.all()]
            ticket.delete()
            # remove the stored files once the rows are really gone
            transaction.on_commit(lambda files=files: [f.delete(save=False) for f in files])
        count += 1
    return count
