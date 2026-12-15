"""
Shared test data: a small company.

  HR  : hr_boss (manager), hr_ana (member)
  IT  : it_boss (manager), it_sami (member), it_tv (viewer, the TV screen)
  011 : store_boss (store manager), store_clerk (member)
  plus: admin (super admin), outsider (no team)
"""

import pytest
from django.core.cache import cache
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.accounts.models import Membership, Team, User

Role = Membership.Role


@pytest.fixture(autouse=True)
def _clear_rate_limits():
    cache.clear()


@pytest.fixture(autouse=True)
def _files_in_temp_folder(settings, tmp_path):
    """Uploaded files go to a temporary folder, never into the project."""
    settings.MEDIA_ROOT = tmp_path / "media"


@pytest.fixture
def org(db):
    hr = Team.objects.create(code="HR", name="Ressources humaines", kind=Team.Kind.DEPARTMENT)
    it = Team.objects.create(code="IT", name="Informatique", kind=Team.Kind.DEPARTMENT)
    store = Team.objects.create(code="011", name="Skechers Bab Ezzouar", kind=Team.Kind.STORE)

    def person(username, team=None, role=Role.MEMBER, **extra):
        user = User.objects.create_user(username=username, password="pw-123456!", **extra)
        if team:
            Membership.objects.create(user=user, team=team, role=role)
        return user

    class Org:
        pass

    o = Org()
    o.hr, o.it, o.store = hr, it, store
    o.hr_boss = person("hr_boss", hr, Role.MANAGER, first_name="Amina")
    o.hr_ana = person("hr_ana", hr)
    o.it_boss = person("it_boss", it, Role.MANAGER)
    o.it_sami = person("it_sami", it, first_name="Sami")
    o.it_tv = person("it_tv", it, Role.VIEWER)
    o.store_boss = person("store_boss", store, Role.MANAGER)
    o.store_clerk = person("store_clerk", store)
    o.outsider = person("outsider")
    o.admin = person("admin", is_superuser=True, is_staff=True)
    return o


@pytest.fixture
def templates(org):
    call_command("seed_templates", verbosity=0)


@pytest.fixture
def api():
    """api(user) -> an API client logged in as that user."""

    def make(user=None):
        client = APIClient()
        if user is not None:
            client.force_authenticate(user)
        return client

    return make
