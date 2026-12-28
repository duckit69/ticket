"""Turn posted HTML form values into what services.py expects."""

from django.utils.translation import gettext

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


def read_request_data(fields: list[dict], post) -> dict:
    """
    A template's request form is posted as req_<name>. A "rows" field is posted
    column by column (req_<name>__<column>, one value per line) and rebuilt here.
    """
    data = {}
    for field in fields:
        name = field["name"]
        if field.get("type") == "rows":
            data[name] = _read_rows(name, field["columns"], post)
        elif field.get("type") == "checkbox":
            data[name] = post.get(f"req_{name}") == "on"
        else:
            data[name] = post.get(f"req_{name}", "").strip()
    return data


def _read_rows(name: str, columns: list[dict], post) -> list[dict]:
    posted = {c["name"]: post.getlist(f"req_{name}__{c['name']}") for c in columns}
    count = max((len(values) for values in posted.values()), default=0)
    rows = []
    for index in range(count):
        row = {}
        for column in columns:
            values = posted[column["name"]]
            value = values[index].strip() if index < len(values) else ""
            # checkboxes in a line are posted as a select ("on" or "") so lines stay aligned
            row[column["name"]] = value == "on" if column.get("type") == "checkbox" else value
        rows.append(row)
    return rows


def describe_answers(fields: list[dict], data: dict) -> list[dict]:
    """
    Filled-in values with their labels, ready to show:
    {"label", "value"} for a plain field, {"label", "columns", "rows"} for a rows field.
    """
    shown = []
    for field in fields:
        value = (data or {}).get(field["name"])
        if value in (None, "", []):
            continue
        label = field.get("label") or field["name"]
        if field.get("type") == "rows":
            columns = field["columns"]
            shown.append(
                {
                    "label": label,
                    "columns": [c.get("label") or c["name"] for c in columns],
                    "rows": [[_shown(c, row.get(c["name"])) for c in columns] for row in value],
                }
            )
        else:
            shown.append({"label": label, "value": _shown(field, value)})
    return shown


def _shown(field: dict, value) -> str:
    if field.get("type") == "checkbox":
        return gettext("Yes") if value else gettext("No")
    if value in (None, ""):
        return ""
    if field.get("type") == "number" and float(value).is_integer():
        return str(int(value))
    return str(value)
