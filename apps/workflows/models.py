"""
Workflow templates for known processes (onboarding, offboarding, equipment...).

A template has numbered **versions**. You edit a *draft* version in the admin,
then publish it. A published version never changes again, and every ticket
remembers the version it was created with. So editing "Onboarding" only
affects new tickets; tickets already in progress keep their steps.

Each version has ordered **steps**. Steps with the same position run in
parallel (for example IT and Facilities at the same time).
"""

from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import Team

from .fields import validate_field_spec


class WorkflowTemplate(models.Model):
    class StartedBy(models.TextChoices):
        ANYONE = "anyone", _("Departments and stores")
        STORES = "stores", _("Stores only")
        DEPARTMENTS = "departments", _("Departments only")

    key = models.SlugField(
        _("key"), unique=True, help_text=_("Stable id used by the API, e.g. onboarding")
    )
    name = models.CharField(_("name"), max_length=120)
    description = models.TextField(_("description"), blank=True)
    is_confidential = models.BooleanField(
        _("confidential"),
        default=False,
        help_text=_("Members do not see these tickets in their queue; the manager assigns them."),
    )
    started_by = models.CharField(
        _("who can send it"),
        max_length=20,
        choices=StartedBy.choices,
        default=StartedBy.ANYONE,
        help_text=_("Who sees this process in New ticket."),
    )
    is_active = models.BooleanField(_("active"), default=True)
    owner_team = models.ForeignKey(
        Team,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="owned_workflows",
        limit_choices_to={"kind": Team.Kind.DEPARTMENT},
        verbose_name=_("managed by"),
        help_text=_("The managers of this department may edit it. Empty: super admins only."),
    )

    class Meta:
        verbose_name = _("workflow template")
        verbose_name_plural = _("workflow templates")

    def __str__(self):
        return self.name

    def can_be_started_from(self, team: Team | None) -> bool:
        """Super admins without a team may start anything."""
        if team is None or self.started_by == self.StartedBy.ANYONE:
            return True
        if self.started_by == self.StartedBy.STORES:
            return team.is_store
        return not team.is_store

    def current_version(self) -> "TemplateVersion | None":
        return self.versions.filter(published_at__isnull=False).order_by("-number").first()


class TemplateVersion(models.Model):
    template = models.ForeignKey(
        WorkflowTemplate,
        on_delete=models.CASCADE,
        related_name="versions",
        verbose_name=_("workflow template"),
    )
    number = models.PositiveIntegerField(_("number"))
    published_at = models.DateTimeField(_("published at"), null=True, blank=True)
    notes = models.CharField(
        _("notes"), max_length=200, blank=True, help_text=_("What changed in this version")
    )
    request_fields = models.JSONField(
        _("request form"),
        default=list,
        blank=True,
        help_text=_(
            "What the sender fills in when creating the ticket, e.g. the new workers "
            '(a "rows" field). Same format as a step\'s form.'
        ),
    )

    class Meta:
        verbose_name = _("template version")
        verbose_name_plural = _("template versions")
        ordering = ["template", "-number"]
        constraints = [
            models.UniqueConstraint(fields=["template", "number"], name="unique_version_number")
        ]

    def __str__(self):
        state = _("published") if self.is_published else _("draft")
        return f"{self.template.name} v{self.number} ({state})"

    @property
    def is_published(self) -> bool:
        return self.published_at is not None

    def publish(self):
        if self.is_published:
            raise ValidationError("This version is already published.")
        if not self.steps.exists():
            raise ValidationError("A version needs at least one step before publishing.")
        self.published_at = timezone.now()
        self.save(update_fields=["published_at"])

    def clean(self):
        validate_field_spec(self.request_fields)
        stored = TemplateVersion.objects.filter(pk=self.pk).first() if self.pk else None
        if stored and stored.is_published and stored.request_fields != self.request_fields:
            raise ValidationError("Published versions cannot change. Create a new draft.")

    def copy_as_draft(self) -> "TemplateVersion":
        """Start the next version from this one, so you only edit what changes."""
        last = self.template.versions.order_by("-number").first()
        draft = TemplateVersion.objects.create(
            template=self.template, number=last.number + 1, request_fields=self.request_fields
        )
        for step in self.steps.all():
            step.pk = None
            step.version = draft
            step.save()
        return draft


class StepDefinition(models.Model):
    version = models.ForeignKey(
        TemplateVersion,
        on_delete=models.CASCADE,
        related_name="steps",
        verbose_name=_("template version"),
    )
    position = models.PositiveIntegerField(
        _("position"), help_text=_("0 = first. Same position = in parallel.")
    )
    name = models.CharField(_("name"), max_length=120, help_text=_("e.g. HR validation"))
    team = models.ForeignKey(
        Team,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name=_("team"),
        help_text=_("Fixed team for this step"),
    )
    goes_to_ticket_store = models.BooleanField(
        _("goes to the ticket's store"),
        default=False,
        help_text=_(
            "Instead of a fixed team, send this step to the store chosen on the ticket "
            "(e.g. the new worker's store)."
        ),
    )
    fields = models.JSONField(
        _("form fields"),
        default=list,
        blank=True,
        help_text=_(
            'Form to fill at this step, e.g. [{"name": "email", "label": "Email", '
            '"type": "email", "required": true}]'
        ),
    )
    skippable = models.BooleanField(
        _("can be skipped"),
        default=False,
        help_text=_("The team manager or a super admin may skip it (with a reason)."),
    )

    class Meta:
        verbose_name = _("template step")
        verbose_name_plural = _("template steps")
        ordering = ["version", "position", "id"]

    def __str__(self):
        target = _("ticket store") if self.goes_to_ticket_store else self.team.code
        return f"{self.position}. {self.name} ({target})"

    def clean(self):
        validate_field_spec(self.fields)
        if bool(self.team_id) == self.goes_to_ticket_store:
            raise ValidationError("Choose either a fixed team or 'goes to ticket store'.")
        if self.version_id and self.version.is_published:
            raise ValidationError("Published versions cannot change. Create a new draft.")
