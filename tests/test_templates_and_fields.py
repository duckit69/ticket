"""Template versions and step forms."""

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command

from apps.workflows.fields import clean_step_data, validate_field_spec
from apps.workflows.models import StepDefinition, TemplateVersion, WorkflowTemplate


def test_seed_is_safe_to_run_twice(templates):
    call_command("seed_templates", verbosity=0)
    assert WorkflowTemplate.objects.count() == 3
    assert TemplateVersion.objects.filter(template__key="onboarding").count() == 1


def test_publishing_rules(org):
    template = WorkflowTemplate.objects.create(key="t", name="T")
    version = TemplateVersion.objects.create(template=template, number=1)
    with pytest.raises(ValidationError):
        version.publish()  # no steps
    StepDefinition.objects.create(version=version, position=0, name="IT", team=org.it)
    version.publish()
    assert template.current_version() == version
    with pytest.raises(ValidationError):
        version.publish()  # already published

    step = version.steps.get()
    with pytest.raises(ValidationError):
        step.full_clean()  # published versions are frozen


def test_step_needs_exactly_one_target(org):
    template = WorkflowTemplate.objects.create(key="t", name="T")
    draft = TemplateVersion.objects.create(template=template, number=1)
    both = StepDefinition(
        version=draft, position=0, name="x", team=org.it, goes_to_ticket_store=True
    )
    with pytest.raises(ValidationError):
        both.clean()
    neither = StepDefinition(version=draft, position=0, name="x")
    with pytest.raises(ValidationError):
        neither.clean()
    assert (
        str(StepDefinition(version=draft, position=1, name="Welcome", goes_to_ticket_store=True))
        == "1. Welcome (magasin du ticket)"
    )


@pytest.mark.parametrize(
    "fields",
    [
        "not a list",
        [{"label": "no name"}],
        [{"name": "a"}, {"name": "a"}],
        [{"name": "password"}],
        [{"name": "a", "type": "file"}],
        [{"name": "a", "type": "choice"}],
    ],
)
def test_bad_field_specs(fields):
    with pytest.raises(ValidationError):
        validate_field_spec(fields)


FORM = [
    {"name": "email", "type": "email", "required": True},
    {"name": "start", "type": "date"},
    {"name": "qty", "type": "number"},
    {"name": "ok", "type": "checkbox"},
    {"name": "size", "type": "choice", "choices": ["S", "M"]},
    {"name": "note", "type": "textarea"},
]


def test_clean_step_data_accepts_good_values():
    cleaned = clean_step_data(
        FORM,
        {
            "email": "a@b.dz",
            "start": "2027-01-04",
            "qty": "2",
            "ok": True,
            "size": "M",
            "note": "hi",
        },
    )
    assert cleaned == {
        "email": "a@b.dz",
        "start": "2027-01-04",
        "qty": 2.0,
        "ok": True,
        "size": "M",
        "note": "hi",
    }


def test_clean_step_data_lists_every_problem():
    with pytest.raises(ValidationError) as error:
        clean_step_data(
            FORM,
            {"start": "tomorrow", "qty": "two", "ok": "yes", "size": "XL", "extra": 1},
        )
    assert set(error.value.message_dict) == {"email", "start", "qty", "ok", "size", "extra"}
    assert error.value.message_dict["email"] == ["This field is required."]
    with pytest.raises(ValidationError):
        clean_step_data(FORM, {"email": "not-an-email"})
