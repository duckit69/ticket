"""Head-office people from HR's reviewed staff sheet."""

import csv
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command

from apps.accounts.models import Membership, Team, User

HEAD = "compte;matricule;prenom;nom;identifiant;email;equipe_code;equipe;role;fonction\n"
SHEET = HEAD + (
    "oui;P0472;Latifa;ZEROUKI;l.zerouki;;LOG;Logistique;manager;Supply Chain Manager\n"
    "oui;P0005;Younes;BOUHERAOUA;y.bouheraoua;y.b@tradifoot.com;LOG;Logistique;member;\n"
    "non;P0101;Kamel;ALLAM;k.allam;;MGX;Moyens généraux;member;agent de sécurité\n"
    "?;P0110;Walid;GRINE;w.grine;;TECH;Technique;member;\n"
)


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "personnel.csv"
    path.write_text(text, encoding="utf-8-sig")
    return path


def test_people_teams_and_passwords(db, tmp_path):
    passwords = tmp_path / "passwords.csv"
    call_command("import_staff", str(write(tmp_path, SHEET)), new_passwords=passwords, verbosity=0)

    log = Team.objects.get(code="LOG")
    assert log.name == "Logistique" and not log.is_store
    boss = User.objects.get(username="l.zerouki")
    assert boss.employee_id == "P0472" and boss.get_full_name() == "Latifa ZEROUKI"
    assert Membership.objects.get(user=boss, team=log).role == "manager"
    assert User.objects.get(username="y.bouheraoua").email == "y.b@tradifoot.com"
    assert not User.objects.filter(username__in=["k.allam", "w.grine"]).exists()  # non / ?

    given = {
        r["username"]: r["password"] for r in csv.DictReader(passwords.open(encoding="utf-8-sig"))
    }
    assert set(given) == {"l.zerouki", "y.bouheraoua"}
    assert boss.check_password(given["l.zerouki"]) and boss.must_change_password


def test_running_again_finds_people_by_staff_number(db, tmp_path):
    call_command("import_staff", str(write(tmp_path, SHEET)), password="Test-1", verbosity=0)
    renamed = SHEET.replace(
        "l.zerouki;;LOG;Logistique;manager",
        "latifa.zerouki;l.z@tradifoot.com;LOG;Logistique;member",
    )
    call_command(
        "import_staff", str(write(tmp_path, renamed)), new_passwords=tmp_path / "p.csv", verbosity=0
    )
    person = User.objects.get(employee_id="P0472")
    assert person.username == "latifa.zerouki" and person.email == "l.z@tradifoot.com"
    assert person.check_password("Test-1")  # kept: not a new account
    assert Membership.objects.get(user=person, team__code="LOG").role == "member"
    assert User.objects.filter(employee_id="P0472").count() == 1


def test_an_existing_account_is_matched_by_username(db, tmp_path):
    hr = Team.objects.create(code="SUP", name="Superviseurs", kind=Team.Kind.DEPARTMENT)
    old = User.objects.create(username="djamel.bouderbala", first_name="Djamel")
    Membership.objects.create(user=old, team=hr)
    sheet = (
        HEAD + "oui;P0300;Djamel eddine;BOUDERBALA;djamel.bouderbala;;SUP;Superviseurs;member;\n"
    )
    call_command("import_staff", str(write(tmp_path, sheet)), verbosity=0)
    old.refresh_from_db()
    assert old.employee_id == "P0300" and old.first_name == "Djamel eddine"
    assert User.objects.count() == 1


def test_a_wrong_line_stops_everything(db, tmp_path):
    bad = HEAD + (
        "oui;P1;A;B;a.b;;LOG;Logistique;manager;\n"
        "oui;P2;C;D;c d;;LOG;Logistique;chef;\n"
        "oui;P3;E;F;a.b;;;Logistique;member;\n"
    )
    with pytest.raises(CommandError) as error:
        call_command("import_staff", str(write(tmp_path, bad)), verbosity=0)
    message = str(error.value)
    assert "line 3" in message and "line 4" in message and "already on line 2" in message
    assert not User.objects.exists() and not Team.objects.exists()


def test_store_workers_are_refused(db, tmp_path):
    Team.objects.create(code="011", name="Skechers Bab Ezzouar", kind=Team.Kind.STORE)
    sheet = HEAD + "oui;P9;A;B;a.b;;011;;member;\n"
    with pytest.raises(CommandError, match="shared account"):
        call_command("import_staff", str(write(tmp_path, sheet)), verbosity=0)
