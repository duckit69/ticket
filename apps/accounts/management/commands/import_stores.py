"""
Create or update the stores, their shared accounts and their supervisors from one sheet.

    python manage.py import_stores stores.csv --new-passwords passwords.csv
    python manage.py import_stores stores.csv --temporary-codes --password "..."   # tests only

stores.csv columns (exported from Excel as "CSV UTF-8"; commas or semicolons):
    cegid_code   the Cegid store code; rows without one are skipped, unless
                 --temporary-codes gives them T01, T02... until the real code is known
    name         e.g. SKECHERS BAB EZZOUAR
    email        the store's mailbox, shared by everyone in the store; if empty, the
                 account is named after the store (X-TEP AMARA -> x.tep.amara)
    supervisor   the area manager who follows the store's tickets (optional)
    region       kept for information
    kind         optional: "store" (default) or "department", e.g. the head office

Each row gets one account: its username is the part of the email before "@"
(e.g. skechers.bez), and it is the manager of its store, so it can send tickets.
Because the account is shared, every ticket sent from a store asks who is asking.

Each supervisor gets an account too (e.g. "Bentarzi Oussama" -> bentarzi.oussama),
in the department SUP (Superviseurs), and follows the tickets of their stores.

A store is found again by its account, so when the real Cegid code replaces a
temporary one, the same store is renamed, not duplicated.

--new-passwords writes a random password for each account that has none yet to the
given file, to hand out; keep that file private and delete it after.
--password sets the same password on every account of the sheet: for tests only.
Running the command again updates names, emails and supervisors; it never deletes anything.
"""

import csv
import re
import secrets
import unicodedata
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import Membership, Team, User

REQUIRED_COLUMNS = {"cegid_code", "name", "email"}
SUPERVISORS_TEAM = ("SUP", "Superviseurs")


class Command(BaseCommand):
    help = "Import stores, their shared accounts and their supervisors from one CSV sheet."

    def add_arguments(self, parser):
        parser.add_argument("sheet", type=Path)
        passwords = parser.add_mutually_exclusive_group()
        passwords.add_argument(
            "--new-passwords",
            type=Path,
            help="Write a random password for each account without one to this CSV file.",
        )
        passwords.add_argument(
            "--password", help="Give every account of the sheet this password (tests only)."
        )
        parser.add_argument(
            "--temporary-codes",
            action="store_true",
            help="Rows without a Cegid code get a temporary one (T01, T02...).",
        )

    @transaction.atomic
    def handle(self, *args, sheet: Path, **options):
        self.options = options
        self.new_passwords: list[dict] = []
        self.supervisors: dict[str, User] = {}
        skipped, count = [], 0
        seen_codes, seen_users = {}, {}

        for line, row in enumerate(_read_sheet(sheet), start=2):
            name, email = _title(row["name"]), row["email"].lower()
            kind = (row.get("kind") or Team.Kind.STORE).lower()
            if kind not in Team.Kind.values:
                raise CommandError(f"Line {line}: kind must be store or department, not {kind!r}.")
            if email and "@" not in email:
                raise CommandError(f"Line {line}: {email!r} is not an email address.")
            # without a mailbox the account is named after the store (X-TEP Amara -> x.tep.amara)
            username = email.split("@", 1)[0] if email else _slug(name)
            account = User.objects.filter(username=username).first()
            team = _team_of(account, kind)
            code = row["cegid_code"] or (team.code if team else "")
            if not code and options["temporary_codes"]:
                code = _next_temporary_code()
            if not code:
                skipped.append(f"line {line} ({name}): no Cegid code")
                continue
            for seen, value in ((seen_codes, code), (seen_users, username)):
                if value in seen:
                    raise CommandError(
                        f"Line {line}: {value!r} is already used on line {seen[value]}."
                    )
                seen[value] = line

            team = self._save_team(team, code, name, kind, row.get("supervisor", ""))
            account = self._save_account(username, email, name, "")
            Membership.objects.update_or_create(
                user=account, team=team, defaults={"role": Membership.Role.MANAGER}
            )
            count += 1

        self._report(count, skipped)

    # --- Saving -------------------------------------------------------------

    def _save_team(self, team, code, name, kind, supervisor_name) -> Team:
        if Team.objects.filter(code=code).exclude(pk=getattr(team, "pk", None)).exists():
            if team is not None:
                raise CommandError(f"Code {code!r} is already used by another team.")
            team = Team.objects.get(code=code)
        team = team or Team(code=code)
        team.code, team.name, team.kind = code, name, kind
        team.supervisor = (
            self._supervisor(supervisor_name)
            if kind == Team.Kind.STORE and supervisor_name
            else None
        )
        team.save()
        return team

    def _supervisor(self, full_name: str) -> User:
        full_name = _title(full_name)
        if full_name not in self.supervisors:
            username = _slug(full_name)
            user = self._save_account(username, "", full_name, "")
            group, _ = Team.objects.get_or_create(
                code=SUPERVISORS_TEAM[0],
                defaults={"name": SUPERVISORS_TEAM[1], "kind": Team.Kind.DEPARTMENT},
            )
            Membership.objects.get_or_create(
                user=user, team=group, defaults={"role": Membership.Role.MEMBER}
            )
            self.supervisors[full_name] = user
        return self.supervisors[full_name]

    def _save_account(self, username, email, first_name, last_name) -> User:
        defaults = {"first_name": first_name, "last_name": last_name}
        if email:
            defaults["email"] = email
        user, created = User.objects.update_or_create(username=username, defaults=defaults)
        if self.options["password"]:
            user.set_password(self.options["password"])
        elif created or not user.has_usable_password():
            if self.options["new_passwords"]:
                password = _password()
                user.set_password(password)
                user.must_change_password = True  # they choose their own at the first sign-in
                self.new_passwords.append(
                    {"name": first_name, "username": username, "password": password}
                )
            else:
                user.set_unusable_password()
        else:
            return user
        user.save(update_fields=["password", "must_change_password"])
        return user

    def _report(self, count, skipped):
        path = self.options["new_passwords"]
        if path and self.new_passwords:
            with path.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=["name", "username", "password"])
                writer.writeheader()
                writer.writerows(self.new_passwords)
        self.stdout.write(self.style.SUCCESS(f"{count} stores and offices imported."))
        if self.supervisors:
            self.stdout.write(
                f"{len(self.supervisors)} supervisors: {', '.join(self.supervisors)}."
            )
        if self.new_passwords:
            self.stdout.write(f"{len(self.new_passwords)} new passwords written to {path}.")
        if self.options["password"]:
            self.stdout.write(
                self.style.WARNING("Every account got the same password: tests only.")
            )
        for reason in skipped:
            self.stdout.write(self.style.WARNING(f"Skipped {reason}."))


# --- Helpers -----------------------------------------------------------------


def _team_of(account: User | None, kind: str) -> Team | None:
    """The team this shared account already manages, to rename it instead of duplicating it."""
    if account is None:
        return None
    membership = (
        Membership.objects.filter(user=account, team__kind=kind, role=Membership.Role.MANAGER)
        .select_related("team")
        .first()
    )
    return membership.team if membership else None


def _next_temporary_code() -> str:
    used = set(Team.objects.filter(code__regex=r"^T\d+$").values_list("code", flat=True))
    number = 1
    while f"T{number:02d}" in used:
        number += 1
    return f"T{number:02d}"


def _read_sheet(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8-sig")
    dialect = csv.Sniffer().sniff(text.splitlines()[0], delimiters=",;")
    reader = csv.DictReader(text.splitlines(), dialect=dialect)
    columns = {c.strip().lower() for c in reader.fieldnames or []}
    missing = REQUIRED_COLUMNS - columns
    if missing:
        raise CommandError(f"Missing columns: {', '.join(sorted(missing))}.")
    return [
        {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()} for row in reader
    ]


def _title(name: str) -> str:
    """SKECHERS BAB EZZOUAR -> Skechers Bab Ezzouar (X-TEP keeps its capitals)."""
    return " ".join(w if w.upper() == "X-TEP" else w.capitalize() for w in name.split())


def _slug(full_name: str) -> str:
    """Bentarzi Oussama -> bentarzi.oussama"""
    plain = unicodedata.normalize("NFKD", full_name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", ".", plain.lower()).strip(".")


def _password() -> str:
    """Easy to read aloud on the phone: no 0/O or 1/l."""
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789"
    return "-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(3))
