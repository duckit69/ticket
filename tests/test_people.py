"""
HR managers and super admins add people and stores from the app; a temporary
password is shown once and must be replaced at the first sign-in.
"""

import html

import pytest
from django.contrib.admin.models import LogEntry
from django.test import Client
from django.urls import reverse

from apps.accounts import people
from apps.accounts.models import Membership, Team, User

Role = Membership.Role


def signed_in(user) -> Client:
    client = Client()
    client.force_login(user)
    return client


def text(response) -> str:
    return html.unescape(response.content.decode())


# --- Who may --------------------------------------------------------------


def test_only_hr_managers_and_super_admins_manage_people(org):
    assert people.can_manage_people(org.hr_boss)
    assert people.can_manage_people(org.admin)
    for user in (org.hr_ana, org.it_boss, org.store_boss, org.outsider):
        assert not people.can_manage_people(user)
        assert signed_in(user).get(reverse("web:people")).status_code == 403
    assert "Personnes" in text(signed_in(org.hr_boss).get(reverse("web:board")))
    assert "Personnes" not in text(signed_in(org.it_boss).get(reverse("web:board")))


def test_the_teams_can_be_changed_in_settings(org, settings):
    settings.PEOPLE_MANAGER_TEAMS = ["IT"]
    assert people.can_manage_people(org.it_boss) and not people.can_manage_people(org.hr_boss)


def test_hr_never_touches_super_admins(org):
    assert not people.can_edit(org.hr_boss, org.admin)
    with pytest.raises(people.PeopleError):
        people.reset_password(org.hr_boss, org.admin)
    page = signed_in(org.hr_boss)
    assert (
        page.post(reverse("web:person", args=[org.admin.pk]), {"action": "password"}).status_code
        == 403
    )
    assert people.can_edit(org.admin, org.hr_boss)


def test_nobody_deactivates_themselves(org):
    with pytest.raises(people.PeopleError):
        people.set_active(org.hr_boss, org.hr_boss, False)
    with pytest.raises(people.PeopleError):
        people.remove_membership(org.hr_boss, org.hr_boss, org.hr)


# --- Adding a person ------------------------------------------------------


def test_hr_adds_a_person_who_then_chooses_a_password(org):
    hr = signed_in(org.hr_boss)
    response = hr.post(
        reverse("web:person-new"),
        {
            "first_name": "Yacine",
            "last_name": "Hamdi",
            "email": "Y.Hamdi@tradifoot.com",
            "username": "",
            "team": org.it.pk,
            "role": "member",
        },
    )
    assert response.status_code == 200 and response["Cache-Control"] == "no-store"
    person = User.objects.get(username="y.hamdi")
    assert person.email == "y.hamdi@tradifoot.com" and person.must_change_password
    assert Membership.objects.get(user=person, team=org.it).role == Role.MEMBER
    password = response.context["password"]
    assert password in text(response)
    assert LogEntry.objects.filter(object_id=str(person.pk), user=org.hr_boss).exists()

    # first sign-in: every page leads to "choose your password" until it is done
    client = Client()
    assert client.login(username="y.hamdi", password=password)
    assert client.get(reverse("web:board")).url == reverse("choose-password")
    assert client.get(reverse("choose-password")).status_code == 200
    weak = client.post(reverse("choose-password"), {"new_password1": "123", "new_password2": "123"})
    assert weak.status_code == 200
    done = client.post(
        reverse("choose-password"),
        {"new_password1": "Bleu-Sahara-2027", "new_password2": "Bleu-Sahara-2027"},
    )
    assert done.url == reverse("web:home")
    person.refresh_from_db()
    assert not person.must_change_password and person.check_password("Bleu-Sahara-2027")
    assert client.get(reverse("web:board")).status_code == 200  # still signed in


def test_usernames_are_suggested_and_unique(org):
    assert people.suggest_username("Lina", "Benali") == "l.benali"
    User.objects.create(username="l.benali")
    assert people.suggest_username("Lina", "Benali") == "l.benali2"
    assert people.suggest_username("Ãmel", "Ben Saïd") == "a.bensaid"
    with pytest.raises(people.PeopleError):
        people.create_person(
            org.hr_boss,
            first_name="L",
            last_name="B",
            username="l.benali",
            email="",
            team=org.hr,
            role="member",
        )
    with pytest.raises(people.PeopleError):
        people.create_person(
            org.hr_boss,
            first_name="L",
            last_name="B",
            username="l benali",
            email="",
            team=org.hr,
            role="member",
        )


# --- A person's page ------------------------------------------------------


def test_hr_changes_teams_roles_and_access(org):
    hr = signed_in(org.hr_boss)
    url = reverse("web:person", args=[org.it_sami.pk])
    assert "Informatique" in text(hr.get(url))

    hr.post(url, {"action": "role", "team": org.it.pk, "role": "manager"})
    assert Membership.objects.get(user=org.it_sami, team=org.it).role == Role.MANAGER
    hr.post(url, {"action": "add-team", "team": org.hr.pk, "role": "member"})
    assert org.it_sami.memberships.count() == 2
    hr.post(url, {"action": "remove-team", "team": org.hr.pk})
    assert org.it_sami.memberships.count() == 1
    hr.post(
        url, {"action": "details", "first_name": "Sami", "last_name": "Benali", "email": "s@x.com"}
    )
    org.it_sami.refresh_from_db()
    assert org.it_sami.email == "s@x.com"

    hr.post(url, {"action": "deactivate"})
    org.it_sami.refresh_from_db()
    assert not org.it_sami.is_active

    response = hr.post(url, {"action": "password"})
    org.it_sami.refresh_from_db()
    assert org.it_sami.check_password(response.context["password"])
    assert org.it_sami.must_change_password


def test_bad_role_is_refused(org):
    hr = signed_in(org.hr_boss)
    url = reverse("web:person", args=[org.it_sami.pk])
    response = hr.post(url, {"action": "role", "team": org.it.pk, "role": "boss"}, follow=True)
    assert "Rôle inconnu" in text(response)
    assert Membership.objects.get(user=org.it_sami, team=org.it).role == Role.MEMBER


# --- Adding a store -------------------------------------------------------


def test_hr_adds_a_store_with_its_shared_account(org):
    area = Team.objects.create(code="SUP", name="Superviseurs", kind=Team.Kind.DEPARTMENT)
    manager = User.objects.create(username="h.houfaf", first_name="Hicham", last_name="Houfaf")
    Membership.objects.create(user=manager, team=area)
    Team.objects.create(code="T01", name="Old", kind=Team.Kind.STORE)

    hr = signed_in(org.hr_boss)
    assert "Hicham Houfaf" in text(hr.get(reverse("web:store-new")))
    response = hr.post(
        reverse("web:store-new"),
        {
            "name": "Skechers  Oran",
            "email": "Skechers.Oran@tradifoot.com",
            "code": "",
            "supervisor": manager.pk,
        },
    )
    store = Team.objects.get(name="Skechers Oran")
    assert store.is_store and store.code == "T02" and store.supervisor == manager
    account = User.objects.get(username="skechers.oran")
    assert account.check_password(response.context["password"]) and account.must_change_password
    assert Membership.objects.get(user=account, team=store).role == Role.MANAGER

    again = hr.post(reverse("web:store-new"), {"name": "X", "email": "skechers.oran@tradifoot.com"})
    assert again.status_code == 200 and "déjà" in text(again)
    taken = hr.post(
        reverse("web:store-new"), {"name": "Y", "email": "yy.store@x.com", "code": "011"}
    )
    assert "déjà" in text(taken)


def test_people_list_search_and_filters(org):
    hr = signed_in(org.hr_boss)
    page = text(hr.get(reverse("web:people"), {"q": "sami"}))
    assert org.it_sami.username in page and org.store_boss.username not in page
    stores = text(hr.get(reverse("web:people"), {"kind": "store"}))
    assert org.store_boss.username in stores and org.it_sami.username not in stores
