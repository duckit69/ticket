"""
Fill an EMPTY test database with a realistic fake Tradifoot, to try the app.

    python manage.py seed_demo            # adds the demo (refuses if tickets already exist)
    python manage.py seed_demo --reset    # deletes ALL tickets, templates, teams, non-admin users

Creates 5 departments, 8 stores, 19 people and 25 tickets spread over the last
3 weeks, at every stage: waiting, in progress, sent back, resolved, closed,
cancelled, onboarding halfway through its route, comments, internal notes, files.
Every demo account uses the password printed at the end.

It only runs with DJANGO_DEBUG=1, so it can never touch the production database.
Store codes are invented: replace them with your real Cegid codes for a pilot.
"""

import random
import struct
import zlib
from datetime import timedelta

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import ApiClient, Membership, Team, User
from apps.tickets import services
from apps.tickets.models import Ticket, TicketCounter, TicketEvent, TicketStep
from apps.tickets.services import Target
from apps.workflows.models import WorkflowTemplate

PASSWORD = "Demo-2026!"  # noqa: S105  (demo accounts only, DEBUG only)
Role = Membership.Role

DEPARTMENTS = [
    ("HR", "Ressources humaines"),
    ("IT", "Informatique"),
    ("LOG", "Logistique"),
    ("VM", "Merchandising"),
    ("FIN", "Finance"),
]
STORES = [
    ("011", "Skechers Bab Ezzouar"),
    ("014", "Skechers Ardis"),
    ("024", "Clarks Oran"),
    ("031", "Footland Constantine"),
    ("037", "Footland Sétif"),
    ("042", "Havaianas Ardis"),
    ("045", "Conforium Hydra"),
    ("052", "Skechers Blida"),
]
# username, first name, last name, team, role
PEOPLE = [
    ("a.cherif", "Amina", "Chérif", "HR", Role.MANAGER),
    ("m.bouzid", "Meriem", "Bouzid", "HR", Role.MEMBER),
    ("n.haddad", "Nadia", "Haddad", "IT", Role.MANAGER),
    ("s.benali", "Sami", "Benali", "IT", Role.MEMBER),
    ("y.meziane", "Yanis", "Meziane", "IT", Role.MEMBER),
    ("tv.it", "Écran", "IT", "IT", Role.VIEWER),
    ("l.amrani", "Lyes", "Amrani", "LOG", Role.MANAGER),
    ("f.saidi", "Farid", "Saïdi", "LOG", Role.MEMBER),
    ("i.kaci", "Imane", "Kaci", "VM", Role.MANAGER),
    ("r.toumi", "Reda", "Toumi", "FIN", Role.MANAGER),
    ("k.ould", "Karim", "Ould", "011", Role.MANAGER),
    ("h.slimani", "Hana", "Slimani", "014", Role.MANAGER),
    ("r.bensaid", "Rym", "Bensaïd", "024", Role.MANAGER),
    ("w.taleb", "Walid", "Taleb", "031", Role.MANAGER),
    ("o.ferhat", "Omar", "Ferhat", "037", Role.MANAGER),
    ("s.kaci", "Sara", "Kaci", "042", Role.MANAGER),
    ("d.lounis", "Dalila", "Lounis", "045", Role.MANAGER),
    ("b.hamidi", "Bilal", "Hamidi", "052", Role.MANAGER),
    ("v.011", "Vendeur", "Bab Ezzouar", "011", Role.MEMBER),
]

# store code, title, details, department, hours ago, what happened since
GENERAL_TICKETS = [
    (
        "011",
        "Caisse 2 bloquée sur l'écran de paiement",
        "Depuis 10 h la caisse reste sur « paiement en cours ». Redémarrage fait.",
        "IT",
        1,
        "photo",
    ),
    (
        "024",
        "Imprimante d'étiquettes : codes-barres illisibles",
        "Les étiquettes sortent pâles, les douchettes ne lisent plus.",
        "IT",
        5,
        "wait",
    ),
    (
        "037",
        "Pas de connexion à Cegid depuis ce matin",
        "Message « serveur injoignable » sur les deux postes.",
        "IT",
        30,
        "wait",
    ),
    ("042", "Nouveau scanner pour la réserve", "", "IT", 8, "wait"),
    ("024", "Terminal de paiement : mot de passe oublié", "", "IT", 3, "claim"),
    ("031", "Écran de la vitrine éteint", "Le grand écran ne s'allume plus.", "IT", 11, "claim"),
    ("045", "Wi-Fi lent dans la réserve", "", "IT", 70, "resolved"),
    ("011", "Badgeuse en panne", "La badgeuse affiche « erreur 12 ».", "IT", 20, "sent_back"),
    ("052", "Souris du poste caisse cassée", "", "IT", 200, "closed"),
    (
        "042",
        "Réassort tongs taille 40 urgent",
        "Plus aucune paire en 40 sur les modèles Brasil.",
        "LOG",
        4,
        "wait",
    ),
    (
        "014",
        "Livraison incomplète : 3 cartons manquants",
        "Bon de livraison BL-88213 : 12 cartons annoncés, 9 reçus.",
        "LOG",
        26,
        "claim",
    ),
    ("037", "Transfert vers Constantine pas encore parti", "", "LOG", 50, "resolved"),
    ("031", "Palette à récupérer (retours fournisseur)", "", "LOG", 300, "closed"),
    (
        "011",
        "Plan de la nouvelle table Go Walk",
        "Nous avons reçu la table, pas le plan d'implantation.",
        "VM",
        6,
        "wait",
    ),
    ("045", "Photo de la vitrine de Noël à valider", "", "VM", 9, "photo_claim"),
    (
        "052",
        "Écart de caisse de 2 400 DA le 12/12",
        "Fond de caisse vérifié deux fois.",
        "FIN",
        40,
        "claim",
    ),
    ("024", "Note de frais déplacement Alger", "", "FIN", 120, "closed"),
    ("014", "Doublon de facture fournisseur", "", "FIN", 2, "cancelled"),
]


class Command(BaseCommand):
    help = "Fill an empty test database with a realistic demo (DEBUG only)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Delete all tickets, templates, teams and non-admin users first.",
        )

    def handle(self, *args, reset=False, **options):
        if not settings.DEBUG:
            raise CommandError("seed_demo only runs with DJANGO_DEBUG=1 (never on production).")
        if reset:
            self._reset()
        elif Ticket.objects.exists():
            raise CommandError("The database already has tickets. Use --reset to start over.")

        random.seed(2026)  # the same demo every time
        with transaction.atomic():
            call_command("seed_templates", verbosity=0)
            teams = self._teams()
            people = self._people(teams)
            count = self._general_tickets(teams, people)
            count += self._template_tickets(teams, people)
        self._print_logins(count)

    # --- Organisation -------------------------------------------------------

    @transaction.atomic
    def _reset(self):
        """Clean slate (DEBUG only). Super admin accounts are kept."""
        Ticket.objects.all().delete()  # with their steps, comments, files and events
        TicketCounter.objects.all().delete()  # numbering starts again at 000001
        WorkflowTemplate.objects.all().delete()  # recreated just after by seed_templates
        ApiClient.objects.filter(service_user__is_superuser=False).delete()
        Membership.objects.all().delete()
        User.objects.filter(is_superuser=False).delete()
        Team.objects.all().delete()
        self.stdout.write("Old demo data deleted.")

    def _teams(self) -> dict:
        teams = {}
        for code, name in DEPARTMENTS:
            teams[code], _ = Team.objects.update_or_create(
                code=code, defaults={"name": name, "kind": Team.Kind.DEPARTMENT}
            )
        for code, name in STORES:
            teams[code], _ = Team.objects.update_or_create(
                code=code, defaults={"name": name, "kind": Team.Kind.STORE}
            )
        return teams

    def _people(self, teams) -> dict:
        people = {}
        for username, first, last, team, role in PEOPLE:
            user, created = User.objects.get_or_create(
                username=username, defaults={"first_name": first, "last_name": last}
            )
            if created:
                user.set_password(PASSWORD)
                user.save()
            Membership.objects.get_or_create(user=user, team=teams[team], defaults={"role": role})
            people[username] = user
        store_managers = {
            team: people[username]
            for username, _, _, team, role in PEOPLE
            if role == Role.MANAGER and team.isdigit()
        }
        people["store_manager"] = store_managers
        return people

    # --- Tickets ------------------------------------------------------------

    def _general_tickets(self, teams, people) -> int:
        workers = {
            "IT": [people["s.benali"], people["y.meziane"]],
            "LOG": [people["f.saidi"], people["l.amrani"]],
            "VM": [people["i.kaci"]],
            "FIN": [people["r.toumi"]],
        }
        for store, title, details, dept, hours, story in GENERAL_TICKETS:
            creator = people["store_manager"][store]
            files = [_picture("photo-magasin.png")] if story.startswith("photo") else []
            ticket = services.create_ticket(
                actor=creator,
                requested_by=_asker(store),
                title=title,
                description=details,
                targets=[Target(team=teams[dept])],
                files=files,
            )
            step = ticket.steps.get()
            worker = random.choice(workers[dept])  # noqa: S311  (demo data, not security)

            if story in {"claim", "photo_claim"}:
                services.claim_step(worker, ticket, step.pk)
                services.add_comment(worker, ticket, "Je m'en occupe.")
            elif story == "sent_back":
                services.send_back(
                    worker,
                    ticket,
                    step.pk,
                    "Quel modèle de badgeuse ? Envoyez une photo de l'étiquette.",
                )
            elif story in {"resolved", "closed"}:
                services.complete_step(worker, ticket, step.pk, comment="C'est réglé.")
                if story == "closed":
                    services.confirm_resolution(creator, ticket)
            elif story == "cancelled":
                services.cancel(creator, ticket, "Erreur de ma part, la facture était correcte.")
            if story == "photo":
                services.add_comment(
                    creator,
                    ticket,
                    "Voici le ticket de la dernière vente.",
                    files=[_pdf("ticket-derniere-vente.pdf")],
                )
            _age(ticket, hours)
        return len(GENERAL_TICKETS)

    def _template_tickets(self, teams, people) -> int:
        amina, nadia, sami = people["a.cherif"], people["n.haddad"], people["s.benali"]

        # Onboarding halfway: HR done, IT working on it, with an internal note
        arrival = services.create_ticket(
            actor=amina,
            title="Arrivée de Lina Kaci, vendeuse",
            template_key="onboarding",
            store=teams["011"],
            description="Début le 4 janvier au magasin de Bab Ezzouar.",
        )
        services.complete_step(
            amina,
            arrival,
            arrival.steps.get(position=0).pk,
            data={"full_name": "Lina Kaci", "job_title": "Vendeuse", "start_date": "2027-01-04"},
        )
        services.assign_step(nadia, arrival, arrival.steps.get(position=1).pk, sami)
        services.add_comment(
            sami, arrival, "Adresse réservée : lina.kaci@tradifoot.dz", internal=True
        )
        services.add_comment(amina, arrival, "Merci de prévoir aussi l'accès à la caisse.")
        _age(arrival, 28)

        # Onboarding at its last step: waiting in the store
        second = services.create_ticket(
            actor=amina,
            title="Arrivée de Yacine Brahimi, conseiller",
            template_key="onboarding",
            store=teams["024"],
        )
        services.complete_step(
            amina,
            second,
            second.steps.get(position=0).pk,
            data={
                "full_name": "Yacine Brahimi",
                "job_title": "Conseiller",
                "start_date": "2026-12-21",
            },
        )
        services.complete_step(  # confidential: the IT manager does it herself
            nadia,
            second,
            second.steps.get(position=1).pk,
            data={"work_email": "yacine.brahimi@tradifoot.dz"},
        )
        services.complete_step(amina, second, second.steps.get(position=2).pk)
        _age(second, 60)

        # Offboarding, confidential, waiting for the HR manager to assign it
        leaving = services.create_ticket(
            actor=people["m.bouzid"],
            title="Départ de Nassim Ait, magasinier",
            template_key="offboarding",
        )
        _age(leaving, 7)

        # Equipment requests from stores
        for store, title, hours in [
            ("031", "Deux douchettes sans fil", 15),
            ("045", "Écran pour la caisse 3", 90),
        ]:
            ticket = services.create_ticket(
                actor=people["store_manager"][store],
                requested_by=_asker(store),
                title=title,
                template_key="equipment-request",
            )
            if hours > 50:
                services.complete_step(
                    people["y.meziane"],
                    ticket,
                    ticket.steps.get(position=0).pk,
                    data={"item": "Écran 22 pouces", "quantity": "1"},
                )
            _age(ticket, hours)

        # Cegid accounts for new store workers: HR confirms, then IT creates them
        waiting_hr = services.create_ticket(
            actor=people["store_manager"]["011"],
            requested_by="Karim Ould",
            title="",
            template_key="compte-cegid",
            request_data={
                "people": [
                    {"full_name": "Bilel Bouzidi", "job": "Conseiller de vente"},
                    {"full_name": "Aymen Djouada", "job": "2ème adjoint responsable"},
                ]
            },
        )
        _age(waiting_hr, 3)
        at_it = services.create_ticket(
            actor=people["store_manager"]["042"],
            requested_by="Samia Kaci",
            title="",
            template_key="compte-cegid",
            request_data={"people": [{"full_name": "Nesrine Hamdi", "job": "Caissier"}]},
        )
        services.complete_step(
            people["a.cherif"], at_it, at_it.steps.get(position=0).pk, data={"hired": True}
        )
        _age(at_it, 26)
        return 7

    # --- Output -------------------------------------------------------------

    def _print_logins(self, count):
        self.stdout.write(self.style.SUCCESS(f"\nDemo ready: {count} tickets."))
        self.stdout.write(f"Every demo account has the password:  {PASSWORD}\n")
        self.stdout.write(
            "Try these accounts (open each in a different browser or private window):"
        )
        for username, who in [
            (
                "k.ould",
                "store manager, Skechers Bab Ezzouar: sends tickets, sees only where they are",
            ),
            ("s.benali", "IT member: takes tickets on the IT board"),
            ("n.haddad", "IT manager: assigns, sees everything sent to IT"),
            ("a.cherif", "HR manager: onboarding / offboarding (confidential)"),
            ("l.amrani", "Logistics manager"),
            ("tv.it", "IT TV screen: open /board/IT/"),
        ]:
            self.stdout.write(f"  {username:<10} {who}")


# --- Helpers ----------------------------------------------------------------


def _age(ticket, hours):
    """Move a ticket back in time so the board shows realistic waiting times."""
    shift = timedelta(hours=hours)
    now = timezone.now()
    Ticket.objects.filter(pk=ticket.pk).update(created_at=now - shift, updated_at=now - shift / 3)
    TicketStep.objects.filter(ticket=ticket, activated_at__isnull=False).update(
        activated_at=now - shift / 2
    )
    TicketEvent.objects.filter(ticket=ticket).update(created_at=now - shift)


def _picture(name: str) -> SimpleUploadedFile:
    """A small real PNG (a grey screen with a blue window), made without extra libraries."""
    width, height = 160, 120
    rows = []
    for y in range(height):
        row = bytearray([0])  # filter byte
        for x in range(width):
            inside = 24 <= x < 136 and 20 <= y < 84
            row += bytes((48, 96, 176) if inside else (205, 208, 214))
        rows.append(bytes(row))

    def chunk(kind, data):
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"".join(rows)))
        + chunk(b"IEND", b"")
    )
    return SimpleUploadedFile(name, png, content_type="image/png")


def _pdf(name: str) -> SimpleUploadedFile:
    return SimpleUploadedFile(name, b"%PDF-1.4\n% demo\n%%EOF\n", content_type="application/pdf")


ASKERS = [
    "Lina Benali",
    "Yacine Hamdi",
    "Sara Mekki",
    "Walid Ziani",
    "Imene Saadi",
    "Amine Rahmani",
]


def _asker(store: str) -> str:
    """Store workers share the store's account; demo tickets name who asked."""
    return ASKERS[int(store) % len(ASKERS)]
