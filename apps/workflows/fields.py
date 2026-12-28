"""
Small form system for workflow steps.

A step's `fields` (and a template's request form) is a list like:
    [{"name": "email", "label": "Email", "type": "email", "required": true},
     {"name": "laptop", "label": "Laptop", "type": "choice", "choices": ["Dell", "HP"]}]

A "rows" field is a small table the person fills line by line, e.g. several
new workers at once:
    {"name": "people", "label": "Collaborateurs", "type": "rows", "required": true,
     "columns": [{"name": "full_name", "label": "Nom", "type": "text", "required": true},
                 {"name": "job", "label": "Poste", "type": "choice", "choices": [...]}]}
Its value is a list of {column name: value}. Columns cannot be "rows" themselves.

Never add passwords or other secrets as fields: tickets are read by many people
and kept for years.
"""

from datetime import date

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

SIMPLE_TYPES = {"text", "textarea", "email", "date", "number", "choice", "checkbox"}
FIELD_TYPES = SIMPLE_TYPES | {"rows"}
FORBIDDEN_NAMES = {"password", "mot_de_passe", "pin", "secret"}
MAX_ROWS = 20


def validate_field_spec(fields, *, allowed_types=FIELD_TYPES) -> None:
    """Check a field list (a step's form or a request form) when an admin saves it."""
    if not isinstance(fields, list):
        raise ValidationError("Fields must be a list.")
    seen = set()
    for field in fields:
        name = field.get("name") if isinstance(field, dict) else None
        if not name:
            raise ValidationError("Every field needs a name.")
        if name in seen:
            raise ValidationError(f"Field {name!r} appears twice.")
        if name.lower() in FORBIDDEN_NAMES:
            raise ValidationError(f"Field {name!r}: never store secrets in tickets.")
        kind = field.get("type", "text")
        if kind not in allowed_types:
            raise ValidationError(f"Field {name!r}: type must be one of {sorted(allowed_types)}.")
        if kind == "choice" and not field.get("choices"):
            raise ValidationError(f"Field {name!r}: a choice field needs choices.")
        if kind == "rows":
            if not field.get("columns"):
                raise ValidationError(f"Field {name!r}: a rows field needs columns.")
            validate_field_spec(field["columns"], allowed_types=SIMPLE_TYPES)
        seen.add(name)


def clean_step_data(fields: list[dict], data: dict) -> dict:
    """
    Check what a user filled in for a step and return the cleaned values.
    Raises ValidationError({field_name: message}) listing every problem at once.
    """
    data = data or {}
    cleaned, errors = {}, {}

    for field in fields:
        name, kind = field["name"], field.get("type", "text")
        value = data.get(name)

        if value in (None, "", []):
            if field.get("required"):
                errors[name] = "This field is required."
            continue
        try:
            cleaned[name] = _clean_value(kind, value, field)
        except (ValueError, ValidationError) as error:
            errors[name] = _message(error)

    unknown = set(data) - {field["name"] for field in fields}
    for name in sorted(unknown):
        errors[name] = "Unknown field for this step."

    if errors:
        raise ValidationError(errors)
    return cleaned


def _clean_value(kind: str, value, field: dict):
    if kind == "rows":
        return _clean_rows(value, field)
    if kind == "email":
        validate_email(value)
        return value
    if kind == "date":
        return date.fromisoformat(str(value)).isoformat()
    if kind == "number":
        return float(value)
    if kind == "checkbox":
        if not isinstance(value, bool):
            raise ValueError("Must be true or false.")
        return value
    if kind == "choice" and value not in field["choices"]:
        raise ValueError(f"Must be one of {field['choices']}.")
    return str(value)


def _clean_rows(value, field: dict) -> list[dict]:
    """Each line is checked like a small form; empty lines are dropped."""
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise ValueError("Must be a list of lines.")
    rows = [row for row in value if any(v not in (None, "", False) for v in row.values())]
    limit = field.get("max_rows", MAX_ROWS)
    if len(rows) > limit:
        raise ValueError(f"Must have at most {limit} lines.")
    if field.get("required") and not rows:
        raise ValueError("Must have at least one line.")
    labels = {c["name"]: c.get("label", c["name"]) for c in field["columns"]}
    cleaned, problems = [], []
    for number, row in enumerate(rows, start=1):
        try:
            cleaned.append(clean_step_data(field["columns"], row))
        except ValidationError as error:
            details = ", ".join(
                f"{labels.get(name, name)}: {' '.join(messages)}"
                for name, messages in error.message_dict.items()
            )
            problems.append(f"line {number} ({details})")
    if problems:
        raise ValueError("Must be filled correctly: " + "; ".join(problems) + ".")
    return cleaned


def _message(error) -> str:
    if isinstance(error, ValidationError):
        return " ".join(error.messages)
    text = str(error)
    return text if text.startswith("Must") else "Invalid value."
