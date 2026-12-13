"""Turn posted HTML form values into what services.py expects."""

from apps.accounts.models import Team, User
from apps.tickets.services import Target


def read_targets(values: list[str]) -> list[Target]:
    """["team:IT", "user:sami"] -> [Target(team=IT), Target(user=sami)]. Skips unknown ones."""
    targets = []
    for value in values:
        kind, _, key = value.partition(":")
        if kind == "team":
            team = Team.objects.filter(code=key, is_active=True).first()
            if team:
                targets.append(Target(team=team))
        elif kind == "user":
            user = User.objects.filter(username=key, is_active=True).first()
            if user:
                targets.append(Target(user=user))
    return targets


def read_step_data(fields: list[dict], post) -> dict:
    """A step form is posted as data_<field name>. Checkboxes become true/false."""
    data = {}
    for field in fields:
        name = field["name"]
        if field.get("type") == "checkbox":
            data[name] = post.get(f"data_{name}") == "on"
        else:
            data[name] = post.get(f"data_{name}", "").strip()
    return data
