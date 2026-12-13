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
    key = models.SlugField(unique=True, help_text="Stable id used by the API, e.g. onboarding")
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    is_confidential = models.BooleanField(
        default=False,
        help_text="Members do not see these tickets in their queue; the manager assigns them.",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = _("workflow template")
        verbose_name_plural = _("workflow templates")

    def __str__(self):
        return self.name

    def current_version(self) -> "TemplateVersion | None":
        return self.versions.filter(published_at__isnull=False).order_by("-number").first()


class TemplateVersion(models.Model):
    template = models.ForeignKey(
        WorkflowTemplate, on_delete=models.CASCADE, related_name="versions"
    )
    number = models.PositiveIntegerField()
    published_at = models.DateTimeField(null=True, blank=True)
    notes = models.CharField(max_length=200, blank=True, help_text="What changed in this version")

    class Meta:
        verbose_name = _("template version")
        verbose_name_plural = _("template versions")
        ordering = ["template", "-number"]
        constraints = [
            models.UniqueConstraint(fields=["template", "number"], name="unique_version_number")
        ]

    def __str__(self):
        state = "published" if self.is_published else "draft"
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

    def copy_as_draft(self) -> "TemplateVersion":
        """Start the next version from this one, so you only edit what changes."""
        last = self.template.versions.order_by("-number").first()
        draft = TemplateVersion.objects.create(template=self.template, number=last.number + 1)
        for step in self.steps.all():
            step.pk = None
            step.version = draft
            step.save()
        return draft


class StepDefinition(models.Model):
    version = models.ForeignKey(TemplateVersion, on_delete=models.CASCADE, related_name="steps")
    position = models.PositiveIntegerField(help_text="0 = first. Same position = in parallel.")
    name = models.CharField(max_length=120, help_text="e.g. HR validation")
    team = models.ForeignKey(
        Team, on_delete=models.PROTECT, null=True, blank=True, help_text="Fixed team for this step"
    )
    goes_to_ticket_store = models.BooleanField(
        default=False,
        help_text="Instead of a fixed team, send this step to the store chosen on the ticket "
        "(e.g. the new worker's store).",
    )
    fields = models.JSONField(
        default=list,
        blank=True,
        help_text='Form to fill at this step, e.g. [{"name": "email", "label": "Email", '
        '"type": "email", "required": true}]',
    )
    skippable = models.BooleanField(
        default=False, help_text="The team manager or a super admin may skip it (with a reason)."
    )

    class Meta:
        verbose_name = _("template step")
        verbose_name_plural = _("template steps")
        ordering = ["version", "position", "id"]

    def __str__(self):
        target = "ticket store" if self.goes_to_ticket_store else self.team.code
        return f"{self.position}. {self.name} ({target})"

    def clean(self):
        validate_field_spec(self.fields)
        if bool(self.team_id) == self.goes_to_ticket_store:
            raise ValidationError("Choose either a fixed team or 'goes to ticket store'.")
        if self.version_id and self.version.is_published:
            raise ValidationError("Published versions cannot change. Create a new draft.")
