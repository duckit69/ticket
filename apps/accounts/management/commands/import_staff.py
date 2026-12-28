"""
Create or update the head-office people from HR's staff sheet, once reviewed.

    python manage.py import_staff import/personnel_comptes.csv --new-passwords import/passwords.csv

The sheet (semicolon or comma CSV, UTF-8) has one line per person:
    compte        oui = gets an account; non or ? = skipped (and listed)
    matricule     HR's staff number (P0472); finds the person again next time
    prenom, nom   first and last name
    identifiant   username, e.g. l.zerouki
    email         optional
    equipe_code   e.g. HR, IT, LOG; created as a department if it does not exist
    equipe        the department's name, used when it is created
    role          manager, member or viewer
Other columns (fonction, service_liste, societe, remarque) are kept for reading only.

Store workers are not in it: each store has one shared account (import_stores).

A person is found by their staff number, else by their username; their name,
email and role in that team are updated; other teams they belong to stay.
Nothing is deleted. New accounts get a temporary password (--new-passwords) that
must be changed at the first sign-in; without it they cannot sign in yet.
"""

import csv
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import Membership, Team, User
from apps.accounts.people import temporary_password

REQUIRED_COLUMNS = {"compte", "prenom", "nom", "identifiant", "equipe_code", "role"}


class Command(BaseCommand):
    help = "Import head-office people from the reviewed staff sheet."

    def add_arguments(self, parser):
        parser.add_argument("sheet", type=Path)
        passwords = parser.add_mutually_exclusive_group()
        passwords.add_argument(
            "--new-passwords",
            type=Path,
            help="Write a temporary password for each new account to this CSV file.",
        )
        passwords.add_argument(
            "--password", help="Give every account of the sheet this password (tests only)."
        )

    @transaction.atomic
    def handle(self, *args, sheet: Path, new_passwords=None, password=None, **options):
        rows = _read_sheet(sheet)
        _check(rows)
        created, updated, skipped, handed_out = 0, 0, [], []
        for line, row in rows:
            name = f"{row['prenom']} {row['nom']}".strip()
            if row["compte"].lower() != "oui":
                skipped.append(f"line {line} ({name}): compte = {row['compte'] or 'vide'}")
                continue
            team = _team(row)
            user, is_new = _person(row)
            if password:
                user.set_password(password)
                user.must_change_password = False
            elif is_new or not user.has_usable_password():
                if new_passwords:
                    secret = temporary_password()
                    user.set_password(secret)
                    user.must_change_password = True
                    handed_out.append({"name": name, "username": user.username, "password": secret})
                else:
                    user.set_unusable_password()
            user.save()
            Membership.objects.update_or_create(
                user=user, team=team, defaults={"role": row["role"].lower()}
            )
            created, updated = created + is_new, updated + (not is_new)

        if new_passwords and handed_out:
            with new_passwords.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=["name", "username", "password"])
                writer.writeheader()
                writer.writerows(handed_out)
        self.stdout.write(self.style.SUCCESS(f"{created} people added, {updated} updated."))
        if handed_out:
            self.stdout.write(
                f"{len(handed_out)} temporary passwords written to {new_passwords}: "
                "hand them out, then delete the file."
            )
        if password:
            self.stdout.write(
                self.style.WARNING("Every account got the same password: tests only.")
            )
        for reason in skipped:
            self.stdout.write(self.style.WARNING(f"Skipped {reason}."))


def _read_sheet(path: Path) -> list[tuple[int, dict]]:
    text = path.read_text(encoding="utf-8-sig")
    lines = text.splitlines()
    if not lines:
        raise CommandError("The sheet is empty.")
    dialect = csv.Sniffer().sniff(lines[0], delimiters=",;")
    reader = csv.DictReader(lines, dialect=dialect)
    columns = {(c or "").strip().lower() for c in reader.fieldnames or []}
    missing = REQUIRED_COLUMNS - columns
    if missing:
        raise CommandError(f"Missing columns: {', '.join(sorted(missing))}.")
    return [
        (number, {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()})
        for number, row in enumerate(reader, start=2)
    ]


def _check(rows) -> None:
    """Refuse the whole sheet before changing anything if a kept line is wrong."""
    problems, seen = [], {}
    for line, row in rows:
        if row["compte"].lower() != "oui":
            continue
        if row["role"].lower() not in Membership.Role.values:
            problems.append(f"line {line}: role {row['role']!r} (manager, member or viewer)")
        if not row["identifiant"] or " " in row["identifiant"]:
            problems.append(f"line {line}: identifiant {row['identifiant']!r}")
        if not row["equipe_code"]:
            problems.append(f"line {line}: no equipe_code")
        key = row["identifiant"].lower()
        if key in seen:
            problems.append(f"line {line}: identifiant {key!r} already on line {seen[key]}")
        seen[key] = line
    if problems:
        raise CommandError("Nothing was imported. Fix these lines:\n  " + "\n  ".join(problems))


def _team(row) -> Team:
    code = row["equipe_code"].upper()
    team, _ = Team.objects.get_or_create(
        code=code,
        defaults={"name": row.get("equipe") or code, "kind": Team.Kind.DEPARTMENT},
    )
    if team.is_store:
        raise CommandError(f"{code} is a store: store workers use the store's shared account.")
    return team


def _person(row) -> tuple[User, bool]:
    staff_number = row.get("matricule", "").upper()
    username = row["identifiant"].lower()
    user = None
    if staff_number:
        user = User.objects.filter(employee_id=staff_number).first()
    if user is None:
        user = User.objects.filter(username__iexact=username).first()
    is_new = user is None
    if is_new:
        user = User(username=username)
    elif (
        user.username != username
        and User.objects.filter(username__iexact=username).exclude(pk=user.pk).exists()
    ):
        raise CommandError(f"{username!r} is already used by someone else.")
    else:
        user.username = username
    user.first_name, user.last_name = row["prenom"], row["nom"]
    if staff_number:
        user.employee_id = staff_number
    if row.get("email"):
        user.email = row["email"].lower()
    return user, is_new
