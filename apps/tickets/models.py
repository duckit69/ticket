"""
Tickets.

A ticket is a list of **steps**. Each step sits in a queue (a team or one
person) and may be **claimed** by one person who works on it. Steps run in
order of `position`; steps with the same position run at the same time.

    Ticket.status         where the ticket is in its life (open, resolved...)
    Ticket.current_position   which step(s) are active right now
    TicketStep.state      pending -> active -> done / skipped

Every change also writes a TicketEvent (see events.py). Events are never
edited, so they are the full history, the source for KPIs, and the feed
other apps read.
"""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import Team
from apps.workflows.models import TemplateVersion


class TicketStatus(models.TextChoices):
    OPEN = "open", _("Open")  # waiting in a queue, nobody on it yet
    IN_PROGRESS = "in_progress", _("In progress")  # someone claimed the active step
    WAITING_ON_REQUESTER = "waiting_on_requester", _("Waiting on requester")  # sent back
    RESOLVED = "resolved", _("Resolved")  # all steps done, creator must confirm
    CLOSED = "closed", _("Closed")
    CANCELLED = "cancelled", _("Cancelled")


FINISHED_STATUSES = {TicketStatus.CLOSED, TicketStatus.CANCELLED}


class Priority(models.TextChoices):
    LOW = "low", _("Low")
    NORMAL = "normal", _("Normal")
    URGENT = "urgent", _("Urgent")


PRIORITY_ORDER = {Priority.URGENT: 0, Priority.NORMAL: 1, Priority.LOW: 2}


class Ticket(models.Model):
    public_id = models.CharField(max_length=20, unique=True, editable=False)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    template_version = models.ForeignKey(
        TemplateVersion, null=True, blank=True, on_delete=models.PROTECT, related_name="tickets"
    )  # empty = a "general" ticket routed by its creator
    is_confidential = models.BooleanField(default=False)
    # stores share one account per store: who in the store asked for it
    requested_by_name = models.CharField(max_length=100, blank=True)
    request_data = models.JSONField(
        default=dict, blank=True
    )  # what the sender filled in the template's request form

    creator = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_tickets"
    )
    creator_team = models.ForeignKey(
        Team,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The department or store the ticket was sent from",
    )
    store = models.ForeignKey(
        Team,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="store_tickets",
        limit_choices_to={"kind": Team.Kind.STORE},
        help_text="The store the ticket is about (Cegid store code)",
    )

    status = models.CharField(
        max_length=30, choices=TicketStatus.choices, default=TicketStatus.OPEN
    )
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.NORMAL)
    current_position = models.PositiveIntegerField(null=True, blank=True)
    version = models.PositiveIntegerField(
        default=1, help_text="Optimistic lock, +1 on every change"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _("ticket")
        verbose_name_plural = _("tickets")
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status", "created_at"])]

    def __str__(self):
        return f"{self.public_id} {self.title}"

    @property
    def is_finished(self) -> bool:
        return self.status in FINISHED_STATUSES

    @property
    def active_steps(self):
        return self.steps.filter(state=TicketStep.State.ACTIVE)


class TicketStep(models.Model):
    class State(models.TextChoices):
        PENDING = "pending", _("Pending")
        ACTIVE = "active", _("Active")
        DONE = "done", _("Done")
        SKIPPED = "skipped", _("Skipped")

    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="steps")
    position = models.PositiveIntegerField()
    name = models.CharField(max_length=120)

    # The queue: exactly one of team / user.
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.PROTECT)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="queued_steps",
    )

    state = models.CharField(max_length=20, choices=State.choices, default=State.PENDING)
    activated_at = models.DateTimeField(null=True, blank=True)  # arrived in the queue
    claimed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="claimed_steps",
    )
    claimed_at = models.DateTimeField(null=True, blank=True)
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="completed_steps",
    )
    completed_at = models.DateTimeField(null=True, blank=True)

    fields = models.JSONField(default=list, blank=True)  # form copied from the template
    data = models.JSONField(default=dict, blank=True)  # what was filled in
    skippable = models.BooleanField(default=False)

    class Meta:
        verbose_name = _("ticket step")
        verbose_name_plural = _("ticket steps")
        ordering = ["position", "id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(team__isnull=False, user__isnull=True)
                    | Q(team__isnull=True, user__isnull=False)
                ),
                name="step_has_one_queue",
            )
        ]
        indexes = [models.Index(fields=["team", "state"])]

    def __str__(self):
        return f"{self.ticket.public_id} step {self.position}: {self.name}"

    @property
    def queue_label(self) -> str:
        """Where the step is, as shown to the creator (never the person's name for teams)."""
        return self.team.name if self.team else str(self.user)

    @property
    def is_finished(self) -> bool:
        return self.state in {self.State.DONE, self.State.SKIPPED}


class Comment(models.Model):
    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    body = models.TextField()
    is_internal = models.BooleanField(
        default=False, help_text="Internal notes are hidden from the ticket creator"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("comment")
        verbose_name_plural = _("comments")
        ordering = ["created_at"]

    def __str__(self):
        return f"Comment {self.pk} on {self.ticket_id}"


def _stored_name(attachment, original_name):
    """Files are stored as tickets/2026/12/<random>.<ext>; the real name stays in the database."""
    extension = original_name.rsplit(".", 1)[-1].lower() if "." in original_name else "bin"
    return f"tickets/{timezone.now():%Y/%m}/{uuid.uuid4().hex}.{extension}"


class Attachment(models.Model):
    """
    A file on a ticket. Posted with a comment (or with the ticket itself, comment empty).
    It follows its comment: files of an internal note are hidden from the requester.
    Downloads always go through a permission check (no public URL).
    """

    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="attachments")
    comment = models.ForeignKey(
        Comment, null=True, blank=True, on_delete=models.CASCADE, related_name="attachments"
    )
    file = models.FileField(upload_to=_stored_name, max_length=200)
    name = models.CharField(max_length=200, help_text="Original file name, cleaned")
    content_type = models.CharField(max_length=120)
    size = models.PositiveIntegerField()
    inline = models.BooleanField(default=False, help_text="A picture the browser may display")
    is_internal = models.BooleanField(default=False)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("attachment")
        verbose_name_plural = _("attachments")
        ordering = ["created_at", "id"]

    def __str__(self):
        return self.name

    @property
    def is_picture(self) -> bool:
        return self.inline


class TicketEvent(models.Model):
    """
    One thing that happened to a ticket. Append-only.

    `id` only grows, so other apps read the feed with ?after=<last id seen>.
    The payload never contains form values (personal data), only field names,
    so HR data can be deleted later without touching the history.
    """

    class Type(models.TextChoices):
        CREATED = "ticket.created"
        UPDATED = "ticket.updated"
        STEP_ACTIVATED = "step.activated"
        STEP_CLAIMED = "step.claimed"
        STEP_UNCLAIMED = "step.unclaimed"
        STEP_ASSIGNED = "step.assigned"
        STEP_COMPLETED = "step.completed"
        STEP_SKIPPED = "step.skipped"
        STEP_ADDED = "step.added"  # forwarded to another team
        SENT_BACK = "ticket.sent_back"  # a step rejected the ticket
        RESUBMITTED = "ticket.resubmitted"
        RESOLVED = "ticket.resolved"
        REOPENED = "ticket.reopened"
        CLOSED = "ticket.closed"
        CANCELLED = "ticket.cancelled"
        PRIORITY_CHANGED = "ticket.priority_changed"
        COMMENTED = "ticket.commented"

    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="events")
    type = models.CharField(max_length=40, choices=Type.choices)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT
    )  # empty = the system (e.g. auto-close)
    step = models.ForeignKey(TicketStep, null=True, blank=True, on_delete=models.SET_NULL)
    status_after = models.CharField(max_length=30, choices=TicketStatus.choices)
    is_internal = models.BooleanField(default=False)  # hidden from the creator
    payload = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("ticket event")
        verbose_name_plural = _("ticket events")
        ordering = ["id"]

    def __str__(self):
        return f"#{self.pk} {self.type} {self.ticket.public_id}"


class TicketCounter(models.Model):
    """Gives TCK-2026-000001, TCK-2026-000002... without gaps from concurrent creates."""

    year = models.PositiveIntegerField(primary_key=True)
    last_number = models.PositiveIntegerField(default=0)

    def __str__(self):
        return f"{self.year}: {self.last_number}"


class IdempotencyRecord(models.Model):
    """The saved answer to a create request, replayed if the same Idempotency-Key comes again."""

    owner = models.CharField(max_length=50)  # "user-5" or "client-3"
    key = models.CharField(max_length=100)
    request_hash = models.CharField(max_length=64)
    status_code = models.PositiveSmallIntegerField(null=True)
    response_body = models.JSONField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["owner", "key"], name="unique_idempotency_key")
        ]

    def __str__(self):
        return f"{self.owner} {self.key}"
