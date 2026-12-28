"""Loading the real stores from one sheet: code, name, shared mailbox."""

import csv
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command

from apps.accounts.models import Membership, Team, User

SHEET = """cegid_code;name;email;supervisor;region
011;SKECHERS BAB EZZOUAR;Skechers.Bez@Tradifoot.com;DJAMEL BOUDERBALA;Superviseur Region Centre
024;FOOTLAND DRARIA;draria@footlandstore.com;BENTARZI OUSSAMA;Superviseur Region Ouest
;X-TEP AMARA;;BENTARZI OUSSAMA;Superviseur Region Ouest
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "stores.csv"
    path.write_text(text, encoding="utf-8-sig")
    return path


def test_stores_and_shared_accounts_are_created(db, tmp_path):
    sheet = write(tmp_path, SHEET)
    passwords = tmp_path / "passwords.csv"
    call_command("import_stores", str(sheet), new_passwords=passwords, verbosity=0)

    store = Team.objects.get(code="011")
    assert store.is_store and store.name == "Skechers Bab Ezzouar"
    account = User.objects.get(username="skechers.bez")
    assert account.email == "skechers.bez@tradifoot.com"
    assert account.get_full_name() == "Skechers Bab Ezzouar"
    assert Membership.objects.get(user=account, team=store).role == Membership.Role.MANAGER
    assert not Team.objects.filter(name__icontains="x-tep").exists()  # no code: skipped

    written = list(csv.DictReader(passwords.open(encoding="utf-8-sig")))
    by_user = {r["username"]: r["password"] for r in written}
    # the stores, and their supervisors
    assert set(by_user) == {"skechers.bez", "draria", "djamel.bouderbala", "bentarzi.oussama"}
    assert account.check_password(by_user["skechers.bez"])
    assert account.must_change_password  # chooses their own at the first sign-in

    # running it again changes nothing and keeps the passwords
    call_command("import_stores", str(sheet), new_passwords=tmp_path / "again.csv", verbosity=0)
    account.refresh_from_db()
    assert account.check_password(by_user["skechers.bez"])
    assert not (tmp_path / "again.csv").exists()
    assert Team.objects.filter(kind="store").count() == 2


def test_without_new_passwords_accounts_cannot_sign_in_yet(db, tmp_path):
    call_command("import_stores", str(write(tmp_path, SHEET)), verbosity=0)
    assert not User.objects.get(username="draria").has_usable_password()


def test_commas_and_missing_columns(db, tmp_path):
    comma = "cegid_code,name,email\n031,SKECHERS BLIDA,skechers.blida@tradifoot.com\n"
    call_command("import_stores", str(write(tmp_path, comma)), verbosity=0)
    assert Team.objects.get(code="031").name == "Skechers Blida"
    with pytest.raises(CommandError, match="Missing columns"):
        call_command("import_stores", str(write(tmp_path, "name;email\nA;a@b.c\n")), verbosity=0)


def test_duplicate_code_is_refused(db, tmp_path):
    twice = "cegid_code;name;email\n011;A;a@x.com\n011;B;b@x.com\n"
    with pytest.raises(CommandError, match="already used"):
        call_command("import_stores", str(write(tmp_path, twice)), verbosity=0)
    assert not Team.objects.exists()


# --- Test setup: temporary codes, one password, head office, supervisors ------

FULL = """cegid_code;name;email;supervisor;region;kind
;SKECHERS BAB EZZOUAR;skechers.bez@tradifoot.com;DJAMEL BOUDERBALA;Superviseur Region Centre;
;FOOTLAND DRARIA;draria@footlandstore.com;BENTARZI OUSSAMA;Superviseur Region Ouest;
SIEGE;FOOTLAND SIEGE;cheraga.siege@footlandstore.com;;;department
;X-TEP AMARA;;BENTARZI OUSSAMA;Superviseur Region Ouest;store
"""


def test_temporary_codes_password_head_office_and_supervisors(db, tmp_path):
    sheet = write(tmp_path, FULL)
    call_command("import_stores", str(sheet), temporary_codes=True, password="Test-1", verbosity=0)

    bez = Team.objects.get(name="Skechers Bab Ezzouar")
    assert bez.code == "T01" and bez.is_store
    assert Team.objects.get(name="Footland Draria").code == "T02"
    xtep = User.objects.get(username="x.tep.amara")  # no mailbox: named after the store
    assert xtep.email == "" and Membership.objects.get(user=xtep).team.code == "T03"
    siege = Team.objects.get(code="SIEGE")
    assert not siege.is_store and siege.supervisor is None

    boss = User.objects.get(username="djamel.bouderbala")
    assert bez.supervisor == boss and boss.get_full_name() == "Djamel Bouderbala"
    assert Membership.objects.filter(user=boss, team__code="SUP").exists()
    for username in ("skechers.bez", "draria", "cheraga.siege", "djamel.bouderbala"):
        assert User.objects.get(username=username).check_password("Test-1")

    # the real code arrives later: the same store is renamed, not duplicated
    real = FULL.replace(";SKECHERS BAB EZZOUAR", "011;SKECHERS BAB EZZOUAR")
    call_command("import_stores", str(write(tmp_path, real)), temporary_codes=True, verbosity=0)
    bez.refresh_from_db()
    assert bez.code == "011"
    assert Team.objects.filter(kind="store").count() == 3
    assert Team.objects.get(name="Footland Draria").code == "T02"  # kept
    assert User.objects.get(username="skechers.bez").check_password("Test-1")  # kept


def test_import_org_test_password(db, tmp_path):
    teams = tmp_path / "t.csv"
    teams.write_text("code,name,kind\nHR,Ressources humaines,department\n", encoding="utf-8")
    people = tmp_path / "p.csv"
    people.write_text(
        "username,first_name,last_name,email,team_code,role\n"
        "grh,Ressources humaines,,grh@tradifoot.com,HR,manager\n",
        encoding="utf-8",
    )
    call_command("import_org", teams=teams, people=people, password="Test-1", verbosity=0)
    assert User.objects.get(username="grh").check_password("Test-1")
