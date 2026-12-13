"""
Small form system for workflow steps.

A step's `fields` is a list like:
    [{"name": "email", "label": "Email", "type": "email", "required": true},
     {"name": "laptop", "label": "Laptop", "type": "choice", "choices": ["Dell", "HP"]}]

Never add passwords or other secrets as fields: tickets are read by many people
and kept for years.
"""

from datetime import date

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

FIELD_TYPES = {"text", "textarea", "email", "date", "number", "choice", "checkbox"}
FORBIDDEN_NAMES = {"password", "mot_de_passe", "pin", "secret"}


def validate_field_spec(fields) -> None:
    """Check a template step's field list when an admin saves it."""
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
        if field.get("type", "text") not in FIELD_TYPES:
            raise ValidationError(f"Field {name!r}: type must be one of {sorted(FIELD_TYPES)}.")
        if field.get("type") == "choice" and not field.get("choices"):
            raise ValidationError(f"Field {name!r}: a choice field needs choices.")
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

        if value in (None, ""):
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


def _message(error) -> str:
    if isinstance(error, ValidationError):
        return " ".join(error.messages)
    text = str(error)
    return text if text.startswith("Must") else "Invalid value."
