"""One sign-in page for everyone; signing out always comes back to it."""

from django.test import Client
from django.urls import reverse


def test_admin_sends_to_the_one_sign_in_page(db):
    response = Client().get("/admin/", follow=True)
    assert response.redirect_chain[-1][0] == reverse("login") + "?next=/admin/"
    assert response.status_code == 200
    response = Client().get("/admin/login/?next=/admin/accounts/team/")
    assert response.url == reverse("login") + "?next=/admin/accounts/team/"


def test_super_admin_signs_in_once_and_reaches_settings(org):
    client = Client()
    client.force_login(org.admin)
    assert client.get("/admin/").status_code == 200


def test_staff_page_refuses_others_without_a_loop(org):
    client = Client()
    client.force_login(org.hr_boss)
    response = client.get("/admin/", follow=True)
    assert reverse("login") not in [url for url, _ in response.redirect_chain]
    assert response.status_code == 200
    assert "super admin" in response.content.decode()


def test_sign_out_comes_back_to_the_sign_in_page(org):
    for user in (org.admin, org.store_boss):
        client = Client()
        client.force_login(user)
        assert client.post(reverse("logout")).url == reverse("login")
    client = Client()
    client.force_login(org.admin)
    assert client.post("/admin/logout/").url == reverse("login")
