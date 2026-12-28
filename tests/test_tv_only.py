"""A TV account only ever shows its department's TV page."""

from django.test import Client
from django.urls import reverse


def signed_in(user) -> Client:
    client = Client()
    client.force_login(user)
    return client


def test_tv_account_goes_straight_to_its_screen(org):
    tv = signed_in(org.it_tv)
    screen = reverse("board", args=["IT"])
    for page in (
        reverse("web:home"),
        reverse("web:board"),
        reverse("web:list"),
        reverse("web:my-requests"),
        reverse("web:notifications"),
        reverse("web:new"),
        "/admin/",
    ):
        response = tv.get(page)
        assert response.status_code == 302 and response.url == screen, page
    assert tv.get(screen).status_code == 200


def test_signing_in_as_tv_lands_on_the_screen(org):
    org.it_tv.set_password("Ecran-TV-2027")
    org.it_tv.save()
    client = Client()
    response = client.post(
        reverse("login"), {"username": org.it_tv.username, "password": "Ecran-TV-2027"}, follow=True
    )
    assert response.redirect_chain[-1][0] == reverse("board", args=["IT"])


def test_tv_still_chooses_its_password_and_can_sign_out(org):
    org.it_tv.must_change_password = True
    org.it_tv.save()
    tv = signed_in(org.it_tv)
    assert tv.get(reverse("board", args=["IT"])).url == reverse("choose-password")
    assert tv.get(reverse("choose-password")).status_code == 200
    assert tv.post(reverse("logout")).url == reverse("login")


def test_people_with_a_real_role_are_not_affected(org):
    assert signed_in(org.it_sami).get(reverse("web:list")).status_code == 200
    assert signed_in(org.it_boss).get(reverse("web:board")).status_code == 200
