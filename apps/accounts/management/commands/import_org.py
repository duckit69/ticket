"""
Create or update teams, users and memberships from two CSV files.

    python manage.py import_org --teams teams.csv --people people.csv

teams.csv   : code,name,kind              (kind = department or store)
people.csv  : username,first_name,last_name,email,team_code,role
              (role = manager, member or viewer; one line per membership)

Running it again updates what changed; it never deletes anything.
--password gives every person of people.csv that password (tests only).
New users get an unusable password: they set one with "forgot password"
or an admin sets it, until login comes from the company directory.
"""

import csv
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import Membership, Team, User


class Command(BaseCommand):
    help = "Import teams and people from CSV files."

    def add_arguments(self, parser):
        parser.add_argument("--teams", type=Path)
        parser.add_argument("--people", type=Path)
        parser.add_argument("--password", help="Give every person this password (tests only).")

    @transaction.atomic
    def handle(self, *args, teams=None, people=None, password=None, **options):
        self.password = password
        if not teams and not people:
            raise CommandError("Give --teams and/or --people.")
        if teams:
            self._import_teams(teams)
        if people:
            self._import_people(people)

    def _import_teams(self, path: Path):
        count = 0
        for row in _read_csv(path):
            kind = row["kind"].strip().lower()
            if kind not in Team.Kind.values:
                raise CommandError(f"Unknown kind {kind!r} for team {row['code']}.")
            Team.objects.update_or_create(
                code=row["code"].strip(), defaults={"name": row["name"].strip(), "kind": kind}
            )
            count += 1
        self.stdout.write(self.style.SUCCESS(f"{count} teams imported."))

    def _import_people(self, path: Path):
        count = 0
        for row in _read_csv(path):
            user, created = User.objects.update_or_create(
                username=row["username"].strip(),
                defaults={
                    "first_name": row.get("first_name", "").strip(),
                    "last_name": row.get("last_name", "").strip(),
                    "email": row.get("email", "").strip(),
                },
            )
            if self.password:
                user.set_password(self.password)
                user.save(update_fields=["password"])
            elif created:
                user.set_unusable_password()
                user.save(update_fields=["password"])

            team = Team.objects.filter(code=row["team_code"].strip()).first()
            if team is None:
                raise CommandError(f"Unknown team {row['team_code']!r} for {user.username}.")
            role = row.get("role", "member").strip().lower() or "member"
            if role not in Membership.Role.values:
                raise CommandError(f"Unknown role {role!r} for {user.username}.")
            Membership.objects.update_or_create(user=user, team=team, defaults={"role": role})
            count += 1
        self.stdout.write(self.style.SUCCESS(f"{count} memberships imported."))


def _read_csv(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        yield from csv.DictReader(handle)
