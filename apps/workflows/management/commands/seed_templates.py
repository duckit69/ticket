"""
Create the starting templates: onboarding, offboarding, equipment request.

    python manage.py seed_templates

Safe to run again: a template that already exists is left alone, so your
edits in the admin are never overwritten. Teams HR and IT are created if missing.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.accounts.models import Team
from apps.workflows.models import StepDefinition, TemplateVersion, WorkflowTemplate

STORE = "ticket store"  # marker: the step goes to the store chosen on the ticket

TEMPLATES = [
    {
        "key": "onboarding",
        "name": "Onboarding (new worker)",
        "confidential": True,
        "steps": [
            (
                "HR",
                "Validate the new hire",
                [
                    {"name": "full_name", "label": "Full name", "type": "text", "required": True},
                    {"name": "job_title", "label": "Job title", "type": "text", "required": True},
                    {"name": "start_date", "label": "Start date", "type": "date", "required": True},
                ],
            ),
            (
                "IT",
                "Create email and accounts",
                [
                    {
                        "name": "work_email",
                        "label": "Work email",
                        "type": "email",
                        "required": True,
                    },
                    {"name": "accounts", "label": "Accounts created", "type": "textarea"},
                ],
            ),
            ("HR", "Final HR validation", []),
            (STORE, "Welcome the new worker", []),
        ],
    },
    {
        "key": "offboarding",
        "name": "Offboarding (leaving worker)",
        "confidential": True,
        "steps": [
            (
                "HR",
                "Confirm the departure",
                [
                    {"name": "full_name", "label": "Full name", "type": "text", "required": True},
                    {"name": "last_day", "label": "Last day", "type": "date", "required": True},
                ],
            ),
            (
                "IT",
                "Disable accounts and collect equipment",
                [
                    {
                        "name": "accounts_disabled",
                        "label": "Accounts disabled",
                        "type": "checkbox",
                        "required": True,
                    },
                ],
            ),
            ("HR", "Close the file", []),
        ],
    },
    {
        "key": "equipment-request",
        "name": "Equipment request",
        "confidential": False,
        "steps": [
            (
                "IT",
                "Review the request",
                [
                    {"name": "item", "label": "Item", "type": "text", "required": True},
                    {"name": "quantity", "label": "Quantity", "type": "number", "required": True},
                ],
            ),
            (
                "IT",
                "Prepare and deliver",
                [
                    {"name": "delivered_on", "label": "Delivered on", "type": "date"},
                ],
            ),
        ],
    },
]

DEFAULT_TEAMS = {"HR": "Ressources humaines", "IT": "Informatique"}


class Command(BaseCommand):
    help = "Create the default workflow templates if they do not exist."

    @transaction.atomic
    def handle(self, *args, **options):
        teams = {
            code: Team.objects.get_or_create(
                code=code, defaults={"name": name, "kind": Team.Kind.DEPARTMENT}
            )[0]
            for code, name in DEFAULT_TEAMS.items()
        }

        for spec in TEMPLATES:
            template, created = WorkflowTemplate.objects.get_or_create(
                key=spec["key"],
                defaults={"name": spec["name"], "is_confidential": spec["confidential"]},
            )
            if not created:
                self.stdout.write(f"{template.name}: already exists, left unchanged.")
                continue

            version = TemplateVersion.objects.create(template=template, number=1, notes="Initial")
            for position, (target, name, fields) in enumerate(spec["steps"]):
                StepDefinition.objects.create(
                    version=version,
                    position=position,
                    name=name,
                    team=None if target == STORE else teams[target],
                    goes_to_ticket_store=target == STORE,
                    fields=fields,
                )
            version.publish()
            self.stdout.write(self.style.SUCCESS(f"{template.name}: created and published."))
