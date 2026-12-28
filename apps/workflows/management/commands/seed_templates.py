"""
Create the starting templates: onboarding, offboarding, equipment request,
Cegid account request (sent by a store).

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
        "name": "Arrivée d'un employé",
        "confidential": True,
        "started_by": "departments",
        "steps": [
            (
                "HR",
                "Valider l'embauche",
                [
                    {"name": "full_name", "label": "Nom complet", "type": "text", "required": True},
                    {"name": "job_title", "label": "Poste", "type": "text", "required": True},
                    {
                        "name": "start_date",
                        "label": "Date d'arrivée",
                        "type": "date",
                        "required": True,
                    },
                ],
            ),
            (
                "IT",
                "Créer l'e-mail et les comptes",
                [
                    {
                        "name": "work_email",
                        "label": "E-mail professionnel",
                        "type": "email",
                        "required": True,
                    },
                    {"name": "accounts", "label": "Comptes créés", "type": "textarea"},
                ],
            ),
            ("HR", "Validation RH finale", []),
            (STORE, "Accueillir le nouvel employé", []),
        ],
    },
    {
        "key": "offboarding",
        "name": "Départ d'un employé",
        "confidential": True,
        "started_by": "departments",
        "steps": [
            (
                "HR",
                "Confirmer le départ",
                [
                    {"name": "full_name", "label": "Nom complet", "type": "text", "required": True},
                    {"name": "last_day", "label": "Dernier jour", "type": "date", "required": True},
                ],
            ),
            (
                "IT",
                "Désactiver les comptes et récupérer le matériel",
                [
                    {
                        "name": "accounts_disabled",
                        "label": "Comptes désactivés",
                        "type": "checkbox",
                        "required": True,
                    },
                ],
            ),
            ("HR", "Clôturer le dossier", []),
        ],
    },
    {
        "key": "equipment-request",
        "name": "Demande de matériel",
        "confidential": False,
        "steps": [
            (
                "IT",
                "Étudier la demande",
                [
                    {"name": "item", "label": "Article", "type": "text", "required": True},
                    {"name": "quantity", "label": "Quantité", "type": "number", "required": True},
                ],
            ),
            (
                "IT",
                "Préparer et livrer",
                [
                    {"name": "delivered_on", "label": "Livré le", "type": "date"},
                ],
            ),
        ],
    },
]

JOBS = [
    "Conseiller de vente",
    "Caissier",
    "Magasinier",
    "2ème adjoint responsable",
    "1er adjoint responsable",
    "Responsable de magasin",
]

TEMPLATES.append(
    {
        # A store asks for Cegid accounts for its new workers: HR confirms they are
        # really hired, then IT creates the accounts.
        "key": "compte-cegid",
        "name": "Création de compte Cegid",
        "confidential": False,
        "started_by": "stores",
        "request": [
            {
                "name": "people",
                "label": "Collaborateurs",
                "type": "rows",
                "required": True,
                "columns": [
                    {
                        "name": "full_name",
                        "label": "Nom et prénom",
                        "type": "text",
                        "required": True,
                    },
                    {
                        "name": "job",
                        "label": "Poste",
                        "type": "choice",
                        "choices": JOBS,
                        "required": True,
                    },
                    {"name": "start_date", "label": "Date d'arrivée", "type": "date"},
                ],
            },
        ],
        "steps": [
            (
                "HR",
                "Confirmer le recrutement",
                [
                    {
                        "name": "hired",
                        "label": "Ces personnes sont bien recrutées dans ce magasin",
                        "type": "checkbox",
                        "required": True,
                    },
                ],
            ),
            (
                "IT",
                "Créer les comptes Cegid",
                [
                    {
                        "name": "logins",
                        "label": "Identifiants Cegid créés (un par personne, sans mot de passe)",
                        "type": "textarea",
                        "required": True,
                    },
                ],
            ),
        ],
    }
)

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
                defaults={
                    "name": spec["name"],
                    "is_confidential": spec["confidential"],
                    "started_by": spec.get("started_by", WorkflowTemplate.StartedBy.ANYONE),
                    # the first department in the process manages it
                    "owner_team": next(
                        (teams[t] for t, _name, _fields in spec["steps"] if t in teams), None
                    ),
                },
            )
            if not created:
                self.stdout.write(f"{template.name}: already exists, left unchanged.")
                continue

            version = TemplateVersion.objects.create(
                template=template,
                number=1,
                notes="Initial",
                request_fields=spec.get("request", []),
            )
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
